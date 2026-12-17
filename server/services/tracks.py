"""Which track is each uploaded entry, and its metadata (data-model.md section 4)."""

from db import keys
from db.store import batches


METADATA_FIELDS = (
    "name",
    "artist",
    "album_artist",
    "album",
    "compilation",
    "genre",
    "year",
    "duration",
    "track_number",
    "disc_number",
    "media_kind",
    "date_added",
    "rating",
    "favorited",
    "disliked",
)


def _normalise(value) -> str:
    return "" if value is None else str(value).strip().lower()


def match_key(metadata: dict) -> str:
    duration = metadata.get("duration")
    parts = [
        _normalise(metadata.get(field))
        for field in (
            "name",
            "artist",
            "album",
            "album_artist",
            "disc_number",
            "track_number",
        )
    ]
    parts.append("" if duration is None else str(round(duration)))
    return "\x1f".join(parts)


def derived_fields(entry: dict) -> dict:
    """The metadata of an entry, with the album grouping of #4"""
    metadata = {field: entry.get(field) for field in METADATA_FIELDS}
    group = entry.get("album_artist") or (
        "Various Artists" if entry.get("compilation") else entry.get("artist")
    )
    album = entry.get("album")
    metadata["album_artist_group"] = group
    metadata["album_key"] = (
        f"{_normalise(album)}\x1f{_normalise(group)}" if _normalise(album) else None
    )
    return metadata


class TrackResolver:
    def __init__(self, store, user_id: str, library_id: str, source: str):
        self.store = store
        self.user_id = user_id
        self.library_id = library_id
        self.source = source

    def _get(self, collection, key_by_item: dict) -> dict:
        """{item: document} for those items whose key exists"""
        found = {}
        for chunk in batches(key_by_item.items()):
            docs = self.store.get_many(collection, [key for _, key in chunk])
            found.update({item: docs[key][0] for item, key in chunk if key in docs})
        return found

    def _add_matches(self, additions: dict):
        """Add {match document key: [track ids]} to the match documents"""
        existing = self.store.get_many("tracks", additions)
        docs = {}
        for key, track_ids in additions.items():
            known = existing[key][0]["track_ids"] if key in existing else []
            merged = list(dict.fromkeys([*known, *track_ids]))
            if merged != known:
                docs[key] = {
                    "type": "match",
                    "doc_version": 1,
                    "user_id": self.user_id,
                    "track_ids": merged,
                }
        self.store.upsert_many("tracks", docs)

    def resolve(self, device_id: str, entries: list, collected_at: str) -> dict:
        """
        Return {persistent_id: track_id}, creating tracks and aliases as needed.

        No two entries are given the same track. Tracks are written before match
        documents and aliases, so an interrupted run resolves the same way again.
        """
        by_pid = {entry["persistent_id"]: entry for entry in entries}
        alias_keys = {
            pid: keys.alias(self.user_id, self.source, device_id, pid) for pid in by_pid
        }
        resolved = {
            pid: doc["track_id"] for pid, doc in self._get("tracks", alias_keys).items()
        }
        forced = self._split_shared(device_id, resolved, by_pid, alias_keys)
        claimed = set(resolved.values())
        unaliased = [pid for pid in by_pid if pid not in resolved]

        own_ids = {
            pid: forced.get(pid) or keys.new_track_id(alias_keys[pid])
            for pid in unaliased
        }
        own_existing = self._get(
            "tracks",
            {pid: keys.track(self.user_id, tid) for pid, tid in own_ids.items()},
        )
        match_keys = {pid: match_key(by_pid[pid]) for pid in unaliased}
        match_docs = self._get(
            "tracks",
            {pid: keys.match(self.user_id, match_keys[pid]) for pid in unaliased},
        )
        candidate_ids = {
            tid for doc in match_docs.values() for tid in doc["track_ids"]
        } - claimed
        candidates = self._get(
            "tracks", {tid: keys.track(self.user_id, tid) for tid in candidate_ids}
        )
        states = self._get(
            "state",
            {
                tid: keys.state(self.user_id, self.library_id, tid)
                for tid in candidate_ids
            },
        )

        def distance(track_id, count):
            high = states.get(track_id, {}).get("play", {}).get("high")
            if high is None or count is None:
                return float("inf")
            return abs(high - count)

        new_tracks, new_matches, new_aliases = {}, {}, {}
        for pid in unaliased:
            entry, track_id = by_pid[pid], own_ids[pid]
            if pid not in own_existing or track_id in claimed:
                usable = [
                    tid
                    for tid in match_docs.get(pid, {}).get("track_ids", [])
                    if tid not in claimed
                    and tid in candidates
                    and match_key(candidates[tid]) == match_keys[pid]
                ]
                if usable and pid not in forced:
                    count = entry.get("played_count")
                    track_id = min(usable, key=lambda t: (distance(t, count), t))
                else:
                    if track_id in claimed:
                        track_id = keys.new_track_id(f"{alias_keys[pid]}::split")
                    key = keys.track(self.user_id, track_id)
                    new_tracks[key] = {
                        "type": "track",
                        "doc_version": 1,
                        "user_id": self.user_id,
                        "canonical_key": key,
                        **derived_fields(entry),
                        "first_seen": collected_at,
                        "metadata_at": collected_at,
                    }
            claimed.add(track_id)
            resolved[pid] = track_id
            match_doc_key = keys.match(self.user_id, match_keys[pid])
            new_matches.setdefault(match_doc_key, []).append(track_id)
            new_aliases[alias_keys[pid]] = {
                "type": "alias",
                "doc_version": 1,
                "user_id": self.user_id,
                "source": self.source,
                "track_id": track_id,
            }

        self.store.insert_many("tracks", new_tracks)
        self._add_matches(new_matches)
        self.store.upsert_many("tracks", new_aliases)
        return resolved

    def _split_shared(self, device_id, resolved, by_pid, alias_keys) -> dict:
        """
        Two entries can alias one track: a removed copy that came back after its
        replacement had been matched to it. Keep the one the state knows, and
        unresolve the rest so they become tracks of their own.

        Returns {persistent_id: forced new track id}.
        """
        sharers = {}
        for pid, track_id in resolved.items():
            sharers.setdefault(track_id, []).append(pid)
        sharers = {tid: pids for tid, pids in sharers.items() if len(pids) > 1}
        states = self._get(
            "state",
            {tid: keys.state(self.user_id, self.library_id, tid) for tid in sharers},
        )

        forced = {}
        for track_id, pids in sharers.items():
            known = (
                states.get(track_id, {})
                .get("devices", {})
                .get(device_id, {})
                .get("persistent_id")
            )
            keep = max(
                pids,
                key=lambda p: (p == known, by_pid[p].get("played_count") or 0),
            )
            for pid in pids:
                if pid != keep:
                    del resolved[pid]
                    forced[pid] = keys.new_track_id(f"{alias_keys[pid]}::split")
        return forced

    def update_metadata(self, resolved: dict, entries: list, collected_at: str):
        """Apply changed metadata from an upload newer than the last change"""
        for chunk in batches(entries):
            track_keys = {
                entry["persistent_id"]: keys.track(
                    self.user_id, resolved[entry["persistent_id"]]
                )
                for entry in chunk
            }
            docs = self.store.get_many("tracks", track_keys.values())
            changed, matches = {}, {}
            for entry in chunk:
                key = track_keys[entry["persistent_id"]]
                doc, cas = docs[key]
                metadata = derived_fields(entry)
                if collected_at <= doc["metadata_at"] or all(
                    doc.get(name) == value for name, value in metadata.items()
                ):
                    continue
                updated = {**doc, **metadata, "metadata_at": collected_at}
                if match_key(updated) != match_key(doc):
                    match_doc_key = keys.match(self.user_id, match_key(updated))
                    matches.setdefault(match_doc_key, []).append(
                        resolved[entry["persistent_id"]]
                    )
                changed[key] = (updated, cas)
            # Match documents first: if interrupted, both are redone
            self._add_matches(matches)
            self.store.save_many("tracks", changed)
