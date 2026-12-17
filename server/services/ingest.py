"""Accepting uploads and turning them into records (data-model.md section 4)."""

import gzip
import json
import threading
from datetime import timedelta

from aw_server.logger import get_logger
from db import keys
from db.bootstrap import utc_now
from db.store import batches
from schemas.upload import payload_hash
from services.delta import CALC_VERSION, Scan, apply_scan
from services.tracks import TrackResolver


CHUNK_TRACKS = 5000


class ConflictError(Exception):
    """This device already sent different content for the same collection time"""


class Ingest:
    def __init__(self, store, retention_days: int = 183):
        self.store = store
        self.retention = timedelta(days=retention_days)
        self._accept_lock = threading.Lock()

    def accept(self, device: dict, upload: dict) -> str:
        """
        Durably store an upload that has passed validation.

        Args:
            device: the authenticated device document
            upload: the loaded upload

        Returns:
            The upload's key
        """
        user_id, device_id = device["user_id"], device["device_id"]
        source, collected_at = upload["source"], upload["collected_at"]
        key = keys.upload(user_id, device_id, source, collected_at)
        digest = payload_hash(upload)

        with self._accept_lock:
            found = self.store.get("uploads", key)
            if found:
                if found[0]["sha256"] != digest:
                    raise ConflictError(key)
                return key

            chunks = 0
            for tracks in batches(upload["tracks"], CHUNK_TRACKS):
                body = json.dumps(tracks, separators=(",", ":")).encode()
                self.store.put_binary(
                    "uploads",
                    keys.raw_chunk(user_id, device_id, source, collected_at, chunks),
                    gzip.compress(body, compresslevel=6),
                    self.retention,
                )
                chunks += 1

            header = {
                "type": "upload",
                "doc_version": 1,
                "user_id": user_id,
                "device_id": device_id,
                "library_id": device["library_id"],
                "source": source,
                "kind": "snapshot",
                "collected_at": collected_at,
                "received_at": utc_now(),
                "schema_version": upload["schema_version"],
                "sha256": digest,
                "track_count": len(upload["tracks"]),
                "chunks": chunks,
                # Until the format carries the library size (proposal P1)
                "complete": True,
                "status": "received",
            }
            self.store.insert("uploads", key, header, durable=True)
        return key

    def pending(self) -> list:
        """[(header key, user_id)] still to process, in processing order"""
        rows = self.store.query(
            "SELECT META().id AS id, user_id FROM uploads "
            'WHERE type="upload" AND user_id IS NOT MISSING AND status="received" '
            "ORDER BY (window_start IS NOT MISSING) DESC, collected_at, META().id"
        )
        return [(row["id"], row["user_id"]) for row in rows]

    def _load_tracks(self, header: dict) -> list:
        tracks = []
        for index in range(header["chunks"]):
            key = keys.raw_chunk(
                header["user_id"],
                header["device_id"],
                header["source"],
                header["collected_at"],
                index,
            )
            tracks += json.loads(gzip.decompress(self.store.get_binary("uploads", key)))
        return tracks

    def _start(self, key: str, header: dict, cas, library: dict) -> str | None:
        """
        Fix on the header what later runs must see the same way. Return the final
        status of an upload that is not to be processed.
        """
        has_baseline = library["baseline_at"] is not None
        if not has_baseline and not header["complete"]:
            return "stored"
        last = library["last_complete_at"]
        if last and header["collected_at"] <= last:
            return "late"

        header["window_start"] = last
        header["is_baseline"] = not has_baseline
        header["first_for_device"] = (
            has_baseline and header["device_id"] not in library["devices"]
        )
        self.store.replace("uploads", key, header, cas)
        return None

    def process(self, key: str) -> str:
        """
        Turn a stored upload into records. Safe to run again after any failure.

        Only one call may run at a time for a user.
        """
        header, cas = self.store.get("uploads", key)
        if header["status"] != "received":
            return header["status"]

        user_id, library_id = header["user_id"], header["library_id"]
        library_key = keys.library(user_id, library_id)

        if "window_start" not in header:
            library = self.store.get("accounts", library_key)[0]
            status = self._start(key, header, cas, library)
            if status:
                return self._finish(key, status)

        entries = self._load_tracks(header)
        resolver = TrackResolver(self.store, user_id, library_id, header["source"])
        resolved = resolver.resolve(
            header["device_id"], entries, header["collected_at"]
        )
        record_count = 0
        for chunk in batches(entries):
            record_count += self._count(key, header, chunk, resolved)
        resolver.update_metadata(resolved, entries, header["collected_at"])
        self._advance_library(library_key, header)

        get_logger().info(
            f"Processed upload of {header['track_count']} tracks, "
            f"{record_count} records"
        )
        return self._finish(key, "processed")

    def _count(self, upload_key, header, entries, resolved) -> int:
        """Apply the delta rules to a batch: records first, then state"""
        user_id, library_id = header["user_id"], header["library_id"]
        scan = Scan(
            device_id=header["device_id"],
            collected_at=header["collected_at"],
            window_start=header["window_start"],
            is_baseline=header["is_baseline"],
            first_for_device=header["first_for_device"],
            complete=header["complete"],
        )
        state_keys = {
            entry["persistent_id"]: keys.state(
                user_id, library_id, resolved[entry["persistent_id"]]
            )
            for entry in entries
        }
        states = self.store.get_many("state", state_keys.values())

        records, changed = {}, {}
        for entry in entries:
            pid = entry["persistent_id"]
            track_id, state_key = resolved[pid], state_keys[pid]
            old, cas = states.get(state_key, (None, None))
            new, plays = apply_scan(old, entry, scan)

            for play in plays:
                record_key = keys.record(
                    play.kind, user_id, library_id, track_id, play.epoch, play.high
                )
                records[record_key] = {
                    "type": "record",
                    "doc_version": 1,
                    "user_id": user_id,
                    "kind": play.kind,
                    "source": header["source"],
                    "track_key": keys.track(user_id, track_id),
                    "library_id": library_id,
                    "epoch": play.epoch,
                    "high": play.high,
                    "delta": play.delta,
                    "listened": [],
                    "count": play.delta,
                    "occurred_at": play.occurred_at,
                    "time_source": play.time_source,
                    "window_start": play.window_start,
                    "window_end": header["collected_at"],
                    "upload_key": upload_key,
                    "calc_version": CALC_VERSION,
                }

            if new is not None and new != old:
                new.update(
                    type="state",
                    doc_version=1,
                    user_id=user_id,
                    library_id=library_id,
                    track_id=track_id,
                )
                changed[state_key] = (new, cas)

        self.store.insert_many("records", records)
        self.store.save_many("state", changed)
        return len(records)

    def _advance_library(self, library_key: str, header: dict):
        if not header["complete"]:
            return
        library, cas = self.store.get("accounts", library_key)
        collected_at = header["collected_at"]
        library["baseline_at"] = library["baseline_at"] or collected_at
        library["last_complete_at"] = max(
            library["last_complete_at"] or collected_at, collected_at
        )
        if header["device_id"] not in library["devices"]:
            library["devices"].append(header["device_id"])
        self.store.replace("accounts", library_key, library, cas, durable=True)

    def _finish(self, key: str, status: str) -> str:
        header, cas = self.store.get("uploads", key)
        header["status"] = status
        self.store.replace("uploads", key, header, cas, durable=True)
        return status
