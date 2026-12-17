import time

import pytest

from db import migrations
from db.bootstrap import (
    BootstrapError,
    apply_migrations,
    bootstrap,
    layout_version,
    take_lock,
)
from test.conftest import drop_bucket, make_settings, new_bucket_name


@pytest.fixture
def fresh():
    settings = make_settings(new_bucket_name())
    store = bootstrap(settings)
    yield settings, store
    drop_bucket(store)
    store.close()


def index_states(store):
    return {
        row["name"]: row["state"]
        for row in store.query(
            "SELECT name, state FROM system:indexes WHERE bucket_id=$bucket",
            bucket=store.bucket_name,
        )
    }


def test_creates_layout_and_is_safe_to_run_again(fresh):
    settings, store = fresh
    expected = {name for group in migrations.INDEXES.values() for name in group}
    layout = store.get("meta", "layout")[0]

    assert index_states(store) == {name: "online" for name in expected}
    bucket = store.cluster.buckets().get_bucket(store.bucket_name)
    assert bucket.num_replicas == 0 and not bucket.flush_enabled

    bootstrap(settings).close()

    assert store.get("meta", "layout")[0] == layout
    assert store.get("meta", "migration_lock") is None


def test_applies_later_migrations_once(fresh):
    _, store = fresh
    calls = []
    steps = [*migrations.MIGRATIONS, (2, lambda s, d: calls.append(2))]

    apply_migrations(store, time.monotonic() + 30, steps)
    apply_migrations(store, time.monotonic() + 30, steps)

    assert calls == [2]
    assert layout_version(store) == 2


def test_refuses_a_newer_layout(fresh):
    settings, store = fresh
    store.upsert("meta", "layout", {"version": 99, "applied": []})

    with pytest.raises(BootstrapError, match="version 99"):
        bootstrap(settings)


def test_takes_over_a_stale_lock(fresh):
    _, store = fresh
    store.upsert(
        "meta", "migration_lock", {"owner": "gone", "at": "2020-01-01T00:00:00Z"}
    )

    take_lock(store, "me", time.monotonic() + 5)

    assert store.get("meta", "migration_lock")[0]["owner"] == "me"


def test_waits_on_a_fresh_lock_then_gives_up(fresh):
    _, store = fresh
    take_lock(store, "first", time.monotonic() + 5)

    with pytest.raises(BootstrapError, match="lock"):
        take_lock(store, "second", time.monotonic() + 2)


def test_bad_password_is_a_clear_error():
    settings = make_settings(new_bucket_name(), couchbase_password="wrong-password")

    with pytest.raises(BootstrapError, match="rejected the username or password"):
        bootstrap(settings)


def test_unreachable_cluster_times_out():
    settings = make_settings(
        new_bucket_name(),
        couchbase_connection_string="couchbase://127.0.0.1:1",
        bootstrap_timeout_seconds=1,
    )

    with pytest.raises(BootstrapError, match="not ready in time"):
        bootstrap(settings)
