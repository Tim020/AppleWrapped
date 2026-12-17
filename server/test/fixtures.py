"""Invented libraries for tests."""

import uuid

from schemas.upload import UploadSchema
from services.accounts import Accounts
from services.ingest import Ingest


def at(day, hour=21):
    return f"2026-01-{day:02d}T{hour:02d}:00:00Z"


def track(number, **values):
    return {
        "persistent_id": f"{number:016X}",
        "name": f"Song {number}",
        "artist": "The Example Band",
        "album_artist": None,
        "album": "Night Ferry",
        "compilation": False,
        "genre": "Indie",
        "year": 2024,
        "duration": 200.0,
        "track_number": number,
        "disc_number": 1,
        "media_kind": "song",
        "date_added": "2025-11-02T18:20:00Z",
        "played_count": 0,
        "skipped_count": 0,
        "played_date": None,
        "skipped_date": None,
        "rating": 0,
        "favorited": False,
        "disliked": False,
        **values,
    }


def payload(device_id, collected_at, tracks):
    return {
        "schema_version": 1,
        "collected_at": collected_at,
        "device_id": device_id,
        "source": "apple_music",
        "tracks": tracks,
    }


class Listener:
    """A new user with one device, so tests never see each other's documents"""

    def __init__(self, store):
        self.store = store
        self.accounts = Accounts(store)
        self.ingest = Ingest(store)
        self.user_id = self.accounts.create_user("Europe/London")
        self.device_id, self.token = self.add_device()

    def add_device(self, **kwargs):
        device_id = str(uuid.uuid4())
        token = self.accounts.register_device(
            self.user_id, device_id, "Study Mac", **kwargs
        )
        return device_id, token

    def accept(self, collected_at, tracks, token=None):
        device = self.accounts.authenticate(token or self.token)
        upload = UploadSchema().load(payload(device["device_id"], collected_at, tracks))
        return self.ingest.accept(device, upload)

    def upload(self, collected_at, tracks, token=None):
        return self.ingest.process(self.accept(collected_at, tracks, token))

    def records(self, kind="play"):
        return self.store.query(
            "SELECT e.* FROM records e WHERE e.user_id=$user AND e.kind=$kind "
            "ORDER BY e.occurred_at, e.`count`",
            user=self.user_id,
            kind=kind,
        )

    def counts(self, kind="play"):
        return [record["count"] for record in self.records(kind)]

    def tracks(self):
        return self.store.query(
            'SELECT t.* FROM tracks t WHERE t.type="track" AND t.user_id=$user '
            "ORDER BY t.name",
            user=self.user_id,
        )
