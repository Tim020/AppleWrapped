"""
Numbered layout migrations. Each must be safe to run again.

Add a new function and append it to MIGRATIONS; never edit one that has shipped.
"""

import time

from couchbase.exceptions import (
    CollectionAlreadyExistsException,
    CouchbaseException,
)

from aw_server.logger import get_logger
from db.store import SCOPE


INDEXES = {
    "records": {
        "ix_records_time": "(user_id, kind, occurred_at, track_key, `count`, time_source)",
        "ix_records_track": "(user_id, track_key, kind, occurred_at)",
    },
    "tracks": {"ix_tracks_added": '(user_id, date_added) WHERE type = "track"'},
    "state": {"ix_state_user": "(user_id, library_id)"},
    "uploads": {
        "ix_uploads": '(user_id, library_id, collected_at, status) WHERE type = "upload"'
    },
}


def retry(action, deadline: float, description: str):
    """Call until it stops raising: new keyspaces take a moment to propagate"""
    delay = 0.2
    while True:
        try:
            return action()
        except CouchbaseException as error:
            if time.monotonic() >= deadline:
                raise
            get_logger().debug(f"Retrying {description}: {type(error).__name__}")
            time.sleep(delay)
            delay = min(delay * 2, 2)


def ensure_collection(store, name: str, deadline: float):
    def create():
        try:
            store.bucket.collections().create_collection(SCOPE, name)
            get_logger().info(f"Created collection {name}")
        except CollectionAlreadyExistsException:
            pass

    retry(create, deadline, f"create collection {name}")
    retry(
        lambda: store.collection(name).exists("probe"),
        deadline,
        f"collection {name} to be usable",
    )


def _index_states(store) -> dict:
    rows = store.query(
        "SELECT name, state FROM system:indexes "
        "WHERE bucket_id=$bucket AND scope_id=$scope",
        bucket=store.bucket_name,
        scope=SCOPE,
    )
    return {row["name"]: row["state"] for row in rows}


def ensure_indexes(store, indexes: dict, deadline: float):
    """Create deferred, build whatever is still deferred, and wait until online"""
    for collection, definitions in indexes.items():
        for name, definition in definitions.items():
            statement = (
                f"CREATE INDEX IF NOT EXISTS {name} ON {collection}{definition} "
                'WITH {"defer_build": true}'
            )
            retry(lambda s=statement: store.query(s), deadline, f"create {name}")

    wanted = {name for definitions in indexes.values() for name in definitions}
    while True:
        states = retry(lambda: _index_states(store), deadline, "read index states")
        if all(states.get(name) == "online" for name in wanted):
            return

        for collection, definitions in indexes.items():
            deferred = [n for n in definitions if states.get(n) == "deferred"]
            if deferred:
                statement = f"BUILD INDEX ON {collection} ({', '.join(deferred)})"
                try:
                    store.query(statement)
                except CouchbaseException as error:
                    # Another build may be in progress; the next pass retries
                    get_logger().debug(f"Build of {collection}: {type(error).__name__}")

        if time.monotonic() >= deadline:
            raise TimeoutError(f"Indexes not online in time: {states}")
        time.sleep(0.5)


def migration_001_initial(store, deadline: float):
    for name in ("accounts", "tracks", "state", "records", "uploads"):
        ensure_collection(store, name, deadline)
    ensure_indexes(store, INDEXES, deadline)


MIGRATIONS = [(1, migration_001_initial)]
