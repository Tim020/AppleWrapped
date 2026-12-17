"""
Integration tests need a throwaway Couchbase on localhost:

    AW_TEST_COUCHBASE_PASSWORD=... pytest

They create their own buckets and drop them afterwards. Without the password
they are skipped.
"""

import os
import time
import uuid

import pytest

from aw_server.settings import Settings


PASSWORD_VARIABLE = "AW_TEST_COUCHBASE_PASSWORD"


def make_settings(bucket: str, **overrides) -> Settings:
    password = os.environ.get(PASSWORD_VARIABLE)
    if not password:
        pytest.skip(f"{PASSWORD_VARIABLE} is not set")
    values = {
        # Always this machine: the tests create and drop buckets
        "couchbase_connection_string": "couchbase://127.0.0.1",
        "couchbase_username": "Administrator",
        "couchbase_password": password,
        "couchbase_bucket": bucket,
        "couchbase_ram_quota_mb": 100,
        **overrides,
    }
    return Settings(environ={}, **values)


def new_bucket_name() -> str:
    return f"aw_test_{uuid.uuid4().hex[:10]}"


def drop_bucket(store):
    store.cluster.buckets().drop_bucket(store.bucket_name)
    time.sleep(1)


@pytest.fixture(scope="session")
def store():
    from db.bootstrap import bootstrap

    result = bootstrap(make_settings(new_bucket_name()))
    yield result
    drop_bucket(result)
    result.close()
