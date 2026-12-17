"""
Thin wrapper over one Couchbase scope: key-value access in batches, and queries.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from couchbase.durability import DurabilityLevel, ServerDurability
from couchbase.exceptions import DocumentExistsException, DocumentNotFoundException
from couchbase.n1ql import QueryScanConsistency
from couchbase.options import (
    GetOptions,
    InsertOptions,
    QueryOptions,
    ReplaceOptions,
    UpsertOptions,
)
from couchbase.transcoder import RawBinaryTranscoder


SCOPE = "app"
BATCH_SIZE = 1000
_WRITERS = 16
# Survives a restart of the single node, which plain writes need not
_DURABLE = ServerDurability(DurabilityLevel.PERSIST_TO_MAJORITY)
_KV_TIMEOUT = timedelta(seconds=15)


def batches(items, size=BATCH_SIZE):
    items = list(items)
    for start in range(0, len(items), size):
        yield items[start : start + size]


class Store:
    def __init__(self, cluster, bucket_name: str):
        self.cluster = cluster
        self.bucket_name = bucket_name
        self.bucket = cluster.bucket(bucket_name)
        self.scope = self.bucket.scope(SCOPE)
        self._pool = ThreadPoolExecutor(_WRITERS, thread_name_prefix="kv")

    def close(self):
        self._pool.shutdown()
        self.cluster.close()

    def collection(self, name: str):
        return self.scope.collection(name)

    def get(self, collection: str, key: str):
        """Return (document, cas), or None if the key does not exist"""
        try:
            result = self.collection(collection).get(
                key, GetOptions(timeout=_KV_TIMEOUT)
            )
        except DocumentNotFoundException:
            return None
        return result.content_as[dict], result.cas

    def get_many(self, collection: str, keys) -> dict:
        """Return {key: (document, cas)} for the keys that exist"""
        found = {}
        for key, result in zip(
            keys := list(keys),
            self._pool.map(lambda k: self.get(collection, k), keys),
            strict=True,
        ):
            if result is not None:
                found[key] = result
        return found

    def insert(self, collection: str, key: str, doc: dict, durable=False) -> bool:
        """Return False, writing nothing, if the key already exists"""
        options = {"durability": _DURABLE} if durable else {}
        try:
            self.collection(collection).insert(
                key, doc, InsertOptions(timeout=_KV_TIMEOUT, **options)
            )
        except DocumentExistsException:
            return False
        return True

    def upsert(self, collection: str, key: str, doc: dict):
        self.collection(collection).upsert(
            key, doc, UpsertOptions(timeout=_KV_TIMEOUT)
        )

    def replace(self, collection: str, key: str, doc: dict, cas, durable=False):
        """Raises CasMismatchException if the document changed since it was read"""
        options = {"durability": _DURABLE} if durable else {}
        self.collection(collection).replace(
            key, doc, ReplaceOptions(cas=cas, timeout=_KV_TIMEOUT, **options)
        )

    def remove(self, collection: str, key: str):
        try:
            self.collection(collection).remove(key)
        except DocumentNotFoundException:
            pass

    def insert_many(self, collection: str, docs: dict):
        """Insert each document, leaving existing keys as they are"""
        list(self._pool.map(lambda kv: self.insert(collection, *kv), docs.items()))

    def upsert_many(self, collection: str, docs: dict):
        list(self._pool.map(lambda kv: self.upsert(collection, *kv), docs.items()))

    def save_many(self, collection: str, docs: dict):
        """Write {key: (document, cas)}; a cas of None means the key must be new"""

        def save(item):
            key, (doc, cas) = item
            if cas is None:
                self.collection(collection).insert(
                    key, doc, InsertOptions(timeout=_KV_TIMEOUT)
                )
            else:
                self.replace(collection, key, doc, cas)

        list(self._pool.map(save, docs.items()))

    def put_binary(self, collection: str, key: str, value: bytes, expiry: timedelta):
        self.collection(collection).upsert(
            key,
            value,
            UpsertOptions(
                transcoder=RawBinaryTranscoder(),
                expiry=expiry,
                durability=_DURABLE,
                timeout=_KV_TIMEOUT,
            ),
        )

    def get_binary(self, collection: str, key: str) -> bytes:
        result = self.collection(collection).get(
            key, GetOptions(transcoder=RawBinaryTranscoder(), timeout=_KV_TIMEOUT)
        )
        return result.content_as[bytes]

    def query(self, statement: str, **params) -> list:
        """Run a query in this scope, seeing all writes made before it"""
        options = QueryOptions(
            named_parameters=params,
            scan_consistency=QueryScanConsistency.REQUEST_PLUS,
            timeout=timedelta(seconds=75),
        )
        return list(self.scope.query(statement, options).rows())
