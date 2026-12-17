"""
Creates whatever is missing in Couchbase before requests are served
(docs/data-model.md section 7). The cluster itself must already exist.
"""

import time
import uuid
from datetime import datetime, timedelta, timezone

from couchbase.auth import PasswordAuthenticator
from couchbase.cluster import Cluster
from couchbase.exceptions import (
    AuthenticationException,
    BucketAlreadyExistsException,
    BucketDoesNotExistException,
    CasMismatchException,
    CouchbaseException,
    ScopeAlreadyExistsException,
)
from couchbase.management.buckets import (
    BucketType,
    CreateBucketSettings,
    StorageBackend,
)
from couchbase.options import ClusterOptions

from aw_server.logger import get_logger
from aw_server.settings import Settings
from db import migrations
from db.store import SCOPE, Store


LOCK_STALE_AFTER = timedelta(minutes=10)


class BootstrapError(RuntimeError):
    """The server cannot start; the message says why"""


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(settings: Settings, deadline: float) -> Cluster:
    address = settings.get("couchbase_connection_string")
    username = settings.get("couchbase_username")
    password = settings.get("couchbase_password")
    if not username or not password:
        raise BootstrapError(
            "Couchbase username and password are not set "
            "(APPLEWRAPPED_COUCHBASE_USERNAME / APPLEWRAPPED_COUCHBASE_PASSWORD)"
        )

    while True:
        try:
            cluster = Cluster(
                address, ClusterOptions(PasswordAuthenticator(username, password))
            )
            cluster.wait_until_ready(timedelta(seconds=10))
            return cluster
        except AuthenticationException as error:
            raise BootstrapError(
                f"Couchbase at {address} rejected the username or password"
            ) from error
        except CouchbaseException as error:
            if time.monotonic() >= deadline:
                raise BootstrapError(
                    f"Couchbase at {address} was not ready in time "
                    f"({type(error).__name__})"
                ) from error
            get_logger().info("Waiting for Couchbase to be ready")
            time.sleep(2)


def ensure_bucket(cluster: Cluster, settings: Settings):
    name = settings.get("couchbase_bucket")
    manager = cluster.buckets()
    try:
        manager.get_bucket(name)
        return
    except BucketDoesNotExistException:
        pass
    except CouchbaseException as error:
        raise BootstrapError(
            f"Not permitted to read bucket {name} ({type(error).__name__})"
        ) from error

    try:
        manager.create_bucket(
            CreateBucketSettings(
                name=name,
                bucket_type=BucketType.COUCHBASE,
                ram_quota_mb=settings.get("couchbase_ram_quota_mb"),
                num_replicas=0,
                flush_enabled=False,
                storage_backend=StorageBackend.COUCHSTORE,
            )
        )
        get_logger().info(f"Created bucket {name}")
    except BucketAlreadyExistsException:
        pass
    except CouchbaseException as error:
        raise BootstrapError(
            f"Could not create bucket {name} ({type(error).__name__}). Creating it "
            "needs the Full Admin role and enough free data memory quota "
            f"({settings.get('couchbase_ram_quota_mb')} MB)."
        ) from error


def ensure_scope_and_meta(store: Store, deadline: float):
    def create_scope():
        try:
            store.bucket.collections().create_scope(SCOPE)
        except ScopeAlreadyExistsException:
            pass

    migrations.retry(create_scope, deadline, "create scope")
    migrations.ensure_collection(store, "meta", deadline)


def layout_version(store: Store) -> int:
    found = store.get("meta", "layout")
    return found[0]["version"] if found else 0


def _check_not_newer(version: int, latest: int):
    if version > latest:
        raise BootstrapError(
            f"The database layout is version {version} but this server only knows "
            f"up to {latest}. Run a newer server."
        )


def take_lock(store: Store, owner: str, deadline: float):
    while True:
        lock = {"type": "lock", "doc_version": 1, "owner": owner, "at": utc_now()}
        if store.insert("meta", "migration_lock", lock):
            return

        found = store.get("meta", "migration_lock")
        if found:
            held, cas = found
            taken = datetime.fromisoformat(held["at"])
            if datetime.now(timezone.utc) - taken > LOCK_STALE_AFTER:
                try:
                    store.replace("meta", "migration_lock", lock, cas)
                    get_logger().warning("Took over a stale migration lock")
                    return
                except CasMismatchException:
                    pass

        if time.monotonic() >= deadline:
            raise BootstrapError("Another instance holds the migration lock")
        time.sleep(1)


def release_lock(store: Store, owner: str):
    found = store.get("meta", "migration_lock")
    if found and found[0]["owner"] == owner:
        store.remove("meta", "migration_lock")


def apply_migrations(store: Store, deadline: float, steps=None):
    steps = migrations.MIGRATIONS if steps is None else steps
    latest = max(number for number, _ in steps)
    version = layout_version(store)
    _check_not_newer(version, latest)
    if version == latest:
        return

    owner = str(uuid.uuid4())
    take_lock(store, owner, deadline)
    try:
        version = layout_version(store)
        _check_not_newer(version, latest)
        for number, step in steps:
            if number <= version:
                continue
            get_logger().info(f"Applying migration {number}")
            step(store, deadline)
            found = store.get("meta", "layout")
            applied = found[0]["applied"] if found else []
            store.upsert(
                "meta",
                "layout",
                {
                    "type": "layout",
                    "doc_version": 1,
                    "version": number,
                    "applied": [*applied, {"version": number, "at": utc_now()}],
                },
            )
    finally:
        release_lock(store, owner)


def bootstrap(settings: Settings) -> Store:
    """Return a Store whose layout is complete and current"""
    deadline = time.monotonic() + settings.get("bootstrap_timeout_seconds")
    cluster = connect(settings, deadline)
    try:
        ensure_bucket(cluster, settings)
        # A new bucket is not immediately usable
        store = migrations.retry(
            lambda: Store(cluster, settings.get("couchbase_bucket")),
            deadline,
            "open bucket",
        )
        ensure_scope_and_meta(store, deadline)
        apply_migrations(store, deadline)
    except (CouchbaseException, TimeoutError) as error:
        raise BootstrapError(
            f"Bootstrap failed: {type(error).__name__}. Check the server log and "
            "that the user has Full Admin."
        ) from error
    get_logger().info("Database layout is ready")
    return store
