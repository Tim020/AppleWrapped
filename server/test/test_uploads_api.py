"""The device agent is built against this contract."""

import gzip
import json
import uuid

import pytest
from tornado.testing import AsyncHTTPTestCase

from aw_server.app_server import AppleWrappedServer
from test.conftest import make_settings
from test.fixtures import Listener, at, payload, track


class TestUploadApi(AsyncHTTPTestCase):
    @pytest.fixture(autouse=True)
    def _use_store(self, store):
        self.store = store

    def get_app(self):
        settings = make_settings(
            self.store.bucket_name, max_body_mb=1, max_decompressed_mb=2
        )
        return AppleWrappedServer(settings, self.store)

    def get_httpserver_options(self):
        return self._app.server_options()

    def setUp(self):
        super().setUp()
        self.listener = Listener(self.store)

    def body(self, collected_at=None, tracks=None, **changes):
        upload = payload(
            self.listener.device_id,
            collected_at or at(1),
            [track(1)] if tracks is None else tracks,
        )
        return json.dumps({**upload, **changes}).encode()

    def post(self, body, token=None, headers=None):
        all_headers = {
            "Authorization": f"Bearer {token or self.listener.token}",
            "Content-Type": "application/json",
            **(headers or {}),
        }
        response = self.fetch(
            "/api/v1/uploads",
            method="POST",
            body=body,
            headers={k: v for k, v in all_headers.items() if v is not None},
        )
        return response.code, json.loads(response.body or b"{}")

    def post_gzip(self, body):
        return self.post(gzip.compress(body), headers={"Content-Encoding": "gzip"})

    def test_stored_and_identical_resend(self):
        assert self.post(self.body()) == (200, {"status": "stored"})
        assert self.post(self.body()) == (200, {"status": "stored"})
        assert self.post_gzip(self.body()) == (200, {"status": "stored"})
        assert len(self.listener.ingest.pending()) >= 1

    def test_conflicting_content(self):
        assert self.post(self.body())[0] == 200
        assert self.post(self.body(tracks=[track(2)]))[0] == 409

    def test_nulls_and_offsets_are_accepted(self):
        sparse = {"persistent_id": "AB12", "name": "", "played_count": None}
        body = self.body("2026-01-01T22:00:00.250+01:00", [sparse])

        assert self.post(body)[0] == 200

    def test_missing_or_wrong_token(self):
        assert self.post(self.body(), headers={"Authorization": None})[0] == 401
        assert self.post(self.body(), token="not-a-token")[0] == 401
        assert self.post(self.body(), headers={"Authorization": "Basic a"})[0] == 401

    def test_revoked_token(self):
        self.listener.accounts.revoke_device(
            self.listener.user_id, self.listener.device_id
        )

        assert self.post(self.body())[0] == 401

    def test_rotated_token_replaces_the_old_one(self):
        old = self.listener.token
        new = self.listener.accounts.register_device(
            self.listener.user_id, self.listener.device_id, "Mac", rotate=True
        )

        assert self.post(self.body(), token=old)[0] == 401
        assert self.post(self.body(), token=new)[0] == 200

    def test_invalid_uploads(self):
        invalid = [
            b"not json",
            b"[]",
            b"[" * 100_000,
            self.body(schema_version=2),
            self.body(source="spotify"),
            self.body(device_id=str(uuid.uuid4())),
            self.body(collected_at="2026-01-01T09:00:00"),
            self.body(collected_at="2999-01-01T09:00:00Z"),
            self.body(tracks=[track(1), track(1)]),
            self.body(tracks=[track(1, persistent_id="not hex")]),
            self.body(tracks=[track(1, played_count=-1)]),
            self.body(tracks=[track(1, played_count="3")]),
            self.body(tracks=[track(1, duration=float("nan"))]),
        ]
        for body in invalid:
            assert self.post(body)[0] == 400, body[:200]

    def test_bad_metadata_does_not_block_the_upload(self):
        bad = track(
            1,
            name="bad \ud800 name",
            album="x" * 20_000,
            rating=500,
            duration=-1,
            year="soon",
            date_added="yesterday",
        )

        assert self.post(self.body(tracks=[bad]))[0] == 200
        self._app.processor.drain()

        [stored] = self.listener.tracks()
        assert stored["name"] == "bad ? name"
        assert len(stored["album"]) == 10_000
        assert [stored[f] for f in ("rating", "duration", "year", "date_added")] == [
            None
        ] * 4

    def test_bad_encodings(self):
        gz = {"Content-Encoding": "gzip"}
        assert self.post(b"plain", headers=gz)[0] == 400
        assert self.post(gzip.compress(self.body())[:-4], headers=gz)[0] == 400
        assert self.post(self.body(), headers={"Content-Encoding": "br"})[0] == 400
        assert self.post(self.body(), headers={"Content-Type": "text/plain"})[0] == 400

    def test_body_too_large(self):
        assert self.post(b"x" * (1024 * 1024 + 1))[0] == 413

    def test_too_large_after_decompression(self):
        assert self.post_gzip(b" " * (2 * 1024 * 1024 + 1))[0] == 413

    def test_database_failure_is_retryable(self):
        from couchbase.exceptions import CouchbaseException

        def fail(*args, **kwargs):
            raise CouchbaseException("down")

        self._app.ingest.accept = fail

        assert self.post(self.body())[0] == 503

    def test_health_and_methods(self):
        assert self.fetch("/api/v1/health").code == 200
        assert self.fetch("/api/v1/uploads").code == 405
