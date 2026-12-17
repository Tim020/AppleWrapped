# Data model (Couchbase)

Design for [#5](https://github.com/Tim020/AppleWrapped/issues/5). It covers what the bootstrap (#6) and ingest API (#7) need, and fixes #2 and #4. All examples are invented.

It replaces the layout in `app/database/couchbase_backend.py` (`tracks`, `snapshots`, `playhistory`, `dailyplays`, `counters`). There is no data to migrate.

## 1. Principles

- **One record per track per scan, only when a count rises.** A record says "this track gained `count` plays (or skips) in this window, the latest at `occurred_at`". Plays and skips are separate records, because each has its own time. Totals are sums over records. There are no daily roll-ups and no guessed per-play times.
- **Raw uploads are kept for 6 months.** Within that time, records and track state can be rebuilt from them.
- **Deterministic keys** make every write safe to repeat. No multi-document transactions are used.
- **Every user document has `user_id`**, in the key and in the body. Every index leads on it.
- **Timestamps** are UTC strings in exactly `YYYY-MM-DDTHH:MM:SSZ` form, so string comparison is time order. Ingest normalises to this.
- Every document has `type` and `doc_version`. Both are omitted from some examples below.
- Ingest turns empty strings into `null`.

## 2. Layout

Bucket `apple_wrapped`, scope `app`, six collections. Scopes and collections are not used per user: a cluster allows [at most 1000 of each](https://docs.couchbase.com/server/current/learn/data/scopes-and-collections.html).

| Collection | Documents | Key |
|---|---|---|
| `accounts` | user | `user::{user_id}` |
| | device | `device::{user_id}::{device_id}` |
| | token lookup (before the user is known) | `token::{sha256(token)}` |
| | library | `library::{user_id}::{library_id}` |
| `tracks` | track | `track::{user_id}::{track_id}` |
| | alias (source ID to track) | `alias::{user_id}::{source}::{device_id}::{persistent_id}` |
| | match (metadata to tracks) | `match::{user_id}::{sha256(match_key)}` |
| `state` | counter state per library and track | `state::{user_id}::{library_id}::{track_id}` |
| `records` | plays or skips found by a scan | `{kind}::{user_id}::{library_id}::{track_id}::{epoch}::{high}` |
| | one play or skip from a listener (later) | `listen::{user_id}::{event_id}` |
| `uploads` | upload header | `upload::{user_id}::{device_id}::{source}::{collected_at}` |
| | raw payload chunk (binary) | `raw::{user_id}::{device_id}::{source}::{collected_at}::{i}` |
| `meta` | layout version, migration lock (no `user_id`) | `layout`, `migration_lock` |

IDs are UUIDs, so keys stay under the [246-byte limit](https://docs.couchbase.com/server/current/learn/clusters-and-availability/size-limitations.html).

A **library** is a set of counters that devices share. Macs using the same iCloud library get the same `library_id`; a Mac with its own separate library gets another. New devices join the user's default library unless configured otherwise.

### Examples

```json
// user::u-7f3a
{"type":"user","doc_version":1,"user_id":"u-7f3a","timezone":"Europe/London","default_library_id":"l-01","created_at":"2030-01-01T09:00:00Z"}

// device::u-7f3a::d-91c2   (token::{hash} holds only user_id and device_id)
{"type":"device","user_id":"u-7f3a","device_id":"d-91c2","library_id":"l-01","token_hash":"ab12...","name":"Study Mac","revoked":false}

// library::u-7f3a::l-01
{"type":"library","user_id":"u-7f3a","library_id":"l-01",
 "baseline_at":"2030-01-01T09:00:00Z","last_complete_at":"2030-01-05T21:00:00Z","devices":["d-91c2"]}

// track::u-7f3a::t-55aa
{"type":"track","user_id":"u-7f3a","canonical_key":"track::u-7f3a::t-55aa",
 "name":"Paper Lanterns","artist":"The Example Band","album_artist":null,"album":"Night Ferry",
 "compilation":false,"album_key":"night ferry\u001fthe example band","album_artist_group":"The Example Band",
 "genre":"Indie","year":2028,"duration":214.3,"track_number":3,"disc_number":1,"media_kind":"song",
 "date_added":"2029-11-02T18:20:00Z","rating":80,"favorited":true,"disliked":false,
 "first_seen":"2030-01-01T09:00:00Z","metadata_at":"2030-01-01T09:00:00Z"}

// alias::u-7f3a::apple_music::d-91c2::0A1B2C3D4E5F6071
{"type":"alias","user_id":"u-7f3a","source":"apple_music","track_id":"t-55aa"}

// match::u-7f3a::{sha256}
{"type":"match","user_id":"u-7f3a","track_ids":["t-55aa"]}

// state::u-7f3a::l-01::t-55aa
{"type":"state","user_id":"u-7f3a","library_id":"l-01","track_id":"t-55aa",
 "play":{"high":14,"epoch":0,"last_date":"2030-01-05T20:11:00Z"},
 "skip":{"high":1,"epoch":0,"last_date":null},
 "devices":{"d-91c2":{"persistent_id":"0A1B2C3D4E5F6071",
   "play":{"seen":14,"epoch":0,"drop_at":null,"drop_count":null},
   "skip":{"seen":1,"epoch":0,"drop_at":null,"drop_count":null}}}}

// play::u-7f3a::l-01::t-55aa::0::14   (the count went from 11 to 14)
{"type":"record","doc_version":1,"user_id":"u-7f3a","kind":"play","source":"apple_music",
 "track_key":"track::u-7f3a::t-55aa","library_id":"l-01","epoch":0,"high":14,
 "delta":3,"listened":[],"count":3,
 "occurred_at":"2030-01-05T20:11:00Z","time_source":"played_date",
 "window_start":"2030-01-04T21:00:00Z","window_end":"2030-01-05T21:00:00Z",
 "upload_key":"upload::u-7f3a::d-91c2::apple_music::2030-01-05T21:00:00Z","calc_version":1}

// upload::u-7f3a::d-91c2::apple_music::2030-01-05T21:00:00Z
{"type":"upload","user_id":"u-7f3a","device_id":"d-91c2","library_id":"l-01","source":"apple_music",
 "kind":"snapshot","collected_at":"2030-01-05T21:00:00Z","received_at":"2030-01-05T21:00:40Z",
 "schema_version":1,"sha256":"9c1e...","track_count":8200,"chunks":2,"complete":true,
 "window_start":"2030-01-04T21:00:00Z","is_baseline":false,"first_for_device":false,"status":"processed"}
```

`time_source` is `listener`, `played_date`, `skipped_date` or `scan` (no time reported, so the scan time is used). `count` is `delta` minus the number of `listened` events; without a listener they are equal.

### Album grouping (#4)

Computed at ingest:

```
album_artist_group = album_artist, else "Various Artists" if compilation, else artist
album_key          = lower(trim(album)) + U+001F + lower(trim(album_artist_group))   (null if no album)
```

## 3. Indexes

No primary indexes. Collections accessed only by key (`accounts`, `meta`) have none.

```sql
CREATE INDEX IF NOT EXISTS ix_records_time  ON records(user_id, kind, occurred_at, track_key, `count`, time_source) WITH {"defer_build":true};
CREATE INDEX IF NOT EXISTS ix_records_track ON records(user_id, track_key, kind, occurred_at) WITH {"defer_build":true};
CREATE INDEX IF NOT EXISTS ix_tracks_added ON tracks(user_id, date_added) WHERE type = "track" WITH {"defer_build":true};
CREATE INDEX IF NOT EXISTS ix_state_user   ON state(user_id, library_id) WITH {"defer_build":true};
CREATE INDEX IF NOT EXISTS ix_uploads      ON uploads(user_id, library_id, collected_at, status) WHERE type = "upload" WITH {"defer_build":true};
```

Then `BUILD INDEX` for any still deferred, one statement per collection. Run with query context `apple_wrapped.app`.

## 4. Ingest and delta rules

### Accepting an upload

1. Resolve the token to `(user_id, device_id)`. The token decides the user; a different `device_id` in the body is rejected.
2. Validate. A `collected_at` more than a day in the future is rejected, because every later upload would then look late. Hash the canonical payload: the validated upload (timestamps normalised, empty strings as `null`, unknown fields dropped), tracks sorted by `persistent_id`, serialised as JSON with sorted keys. A repeated `persistent_id` is rejected.

   A `400` is permanent for the device, so a bad descriptive value must not cause one. Text is cut to 10,000 characters and unstorable characters are replaced; any other metadata or date that is out of range or malformed becomes `null`. Structure, `persistent_id` and the counts are strict.
3. If the header exists with the same hash, return 200 whatever its `status`. A different hash gets 409.
4. Write the gzipped chunks (5,000 tracks each), then the header with `status: "received"`, both with persist-to-majority durability. A header therefore implies all its chunks exist. **Return 200 now**: it means stored, not processed. A 50,000-track library takes too long to process within a request.
5. Process in the background. Uploads are processed one at a time per user, by a single backend instance: any already started first, then in `collected_at` order. A failure is retried with backoff and holds back that user's later uploads. On startup, resume any still `received`. The query filters on `user_id IS NOT MISSING` so that it can use `ix_uploads` across users.

`status` is `received`, `processed`, `late`, or `stored` (kept but never processed: incomplete, before the baseline).

When processing of an upload first starts, `window_start`, `is_baseline` and `first_for_device` are saved on its header, so that a retry decides the same way. `first_for_device` means the library has a baseline and the device is not in the library's `devices`, which is extended when a complete upload is processed.

For each track, write records first, then state (with CAS). Then advance the library, then set the header to `processed`. A crash at any point is fixed by running the upload again: existing record keys are ignored.

### Which track is it?

1. Look up the alias for `(device_id, persistent_id)`. If found, use it. Metadata edits therefore do not split a track.
2. Otherwise build `match_key` from normalised name, artist, album, album_artist, disc number, track number and duration rounded to whole seconds. From the match document, take a track that no other entry in this upload already maps to. If several qualify, take the one whose `high` is closest to the reported count.
3. Otherwise create a track. `track_id` is a UUIDv5 of the alias key, so a retry creates the same one.

Before step 2, a track that already has that UUIDv5 is used: an interrupted run created it. Tracks are written before match documents, and match documents before aliases. A candidate from a match document counts only if its current metadata still gives that `match_key`.

If two entries in one upload alias the same track (a removed copy returned after its replacement had been matched to it), the entry the state knows keeps it. The other is given a new track (UUIDv5 of its alias key plus `::split`), so their counts do not alternate on one state.

Persistent IDs are **not** assumed to match between Macs. We found no Apple documentation either way, only conflicting forum reports.

Changed track metadata is applied if its `collected_at` is newer than `metadata_at`, which records the last change. A value that has become null is applied too.

### Completeness, baseline and order

- A snapshot is **complete** if its track count equals the library size (proposal P1; until then every accepted upload is taken as complete, so the device must not send partial scans).
- The first complete snapshot of a library is the **baseline**: it sets state and creates no records.
- Before the baseline, incomplete uploads are stored but not processed.
- After it, incomplete uploads are processed, but do not advance `last_complete_at`.
- A track missing from a snapshot changes nothing.
- An upload not yet started (no `window_start` on its header) with `collected_at` at or before `last_complete_at` is stored with `status: "late"` and creates no records. A rebuild (section 6) includes it in order.
- A device's first upload to a library that already has a baseline only records what that device sees and raises `high`. The exception is a track whose `played_date` or `skipped_date` is after `last_complete_at` and whose count exceeds `high`: that creates one record with a `delta` of 1. This rule takes precedence over "track with no state" below: with no state, `high` counts as 0, and `date_added` is ignored.

`window_start` is the library's `last_complete_at` when the upload is first processed, saved on the header so a retry gets the same value.

### Counting

Play and skip are handled alike, each with its own `high`, `epoch` and `last_date`. A null count is ignored. For a device's count `c`, where `seen` is that device's previous value:

The device's epoch is **current** when it equals the library's `epoch`, and **old** after another device has applied a reset.

| Device epoch | Case | Action |
|---|---|---|
| current | `c > high` and `c > seen` | One record with `delta = c - high`. Set `high = c`. |
| current | `c <= high` and `c >= seen` | No records. A second Mac reporting synced plays lands here, so they are not counted twice. |
| current | `c < seen` | Possible reset. Set `drop_at` and `drop_count = c`, keeping `seen`. |
| current, reset pending | a later complete snapshot still below `seen` | `epoch += 1`, move the device to it, `high = drop_count`; if `c > high`, one record with `delta = c - high` and `high = c`. Plays made between the two snapshots are kept. |
| old | `c >= seen` | Not yet synced. Record `seen = c`, **keep the old epoch**, no records. Its plays reach other devices through iCloud. |
| old | `c < seen` | It has synced the reset. Move it to the current epoch, then compare `c` with `high` only (new plays if higher). |
| any | The device's `persistent_id` for the track changed and `c < high` | Track was re-added: `epoch += 1` at once, `high = 0` if `date_added > window_start` (so all `c` plays are new), else `high = c`. |

Only complete snapshots set or confirm a pending reset. Confirming needs a `collected_at` later than `drop_at`, so running the same upload again does not confirm its own drop. In the last row, when `high = c` there is nothing to record.

A counter (play or skip) that has only ever been reported as null is treated like a track with no state, not as zero.

A device with no `seen` value starts in the current epoch with `seen = -1`. Record `seen = c` after each row, except while a reset is pending. A count back at or above `seen` cancels a pending reset. A device's epoch only moves forward in the sixth row (or when it applies a reset itself).

Two Macs playing the same track before iCloud has merged their counts are counted once until the merged count arrives. That is expected.

**Write only what changed.** A state document is written only when a value in it changes, and a track document only when its metadata changes. Per-scan "last seen" is the upload header, not a field on every track.

The epoch is part of the record key, so plays after a reset do not collide with earlier ones. `high` makes the key repeatable: a retry computes the same one.

**Track with no state, after the baseline:**

- `date_added > window_start`: all `c` plays are new (`delta = c`).
- Otherwise, if `played_date > window_start`: one new play (`delta = 1`), the rest is old history.
- Otherwise: baseline only.

### Dating (#2)

A record has one time, which is the time of the latest play or skip in it:

- If `played_date` is later than the stored `last_date` and no later than `collected_at`, `occurred_at` is that date and `time_source` is `played_date`. This also dates plays that reach iCloud late.
- Otherwise `occurred_at` is `collected_at` and `time_source` is `scan`.

A reported date later than `collected_at` is ignored. `last_date` advances whenever a later date is reported, with or without a new record. With no stored `last_date`, a `played_date` before the window pulls `window_start` back to that date itself.

Reports put the whole `count` at `occurred_at`. The other plays in the record happened at some earlier point between `window_start` and then; `window_start` is pulled back to the stored `last_date` if `played_date` predates the window. A window that crosses a month or year boundary therefore counts towards the later one. More frequent scans narrow the windows. Skips are dated the same way, from `skipped_date`.

### Listener events (later)

A listener reports `{event_id, persistent_id, kind, occurred_at}`. Batches are stored in `uploads` like snapshots (`kind: "listen"`). Each event becomes its own record with `count: 1` and `time_source: "listener"`, so it shows in reports immediately. The counter will report the same play, so the scan record gives up one:

- **Duplicate:** an `event_id` already present is ignored (key lookup).
- **Listener first:** when a scan writes a record, it adds the ids of unmatched listener records for that track and kind (`occurred_at <= collected_at`, at most `delta`) to `listened`, sets `count = delta - len(listened)`, and marks them `matched_to` its key. A retry picks up those already marked with its key.
- **Scan first:** if a scan record with `count > 0` has a window containing the event time, add the `event_id` to its `listened` (with CAS), reduce `count`, and set `matched_to` on the listener record.

Lookups use `ix_records_track` with `request_plus`. A listener event that never appears in the counter stays as a play. If iCloud delivers a count after a newer listener play, the wrong pair can be matched; totals stay right.

## 5. Report queries

Parameters: `$user`, `$from` (inclusive), `$to` (exclusive), `$limit`. The API turns calendar dates into UTC instants using the user's timezone. Reports use `request_plus` consistency. `c` is the canonical track, which allows cross-source merging (#15).

```sql
-- Overview
SELECT SUM(CASE WHEN e.kind="play" THEN e.`count` ELSE 0 END) AS total_plays,
       SUM(CASE WHEN e.kind="skip" THEN e.`count` ELSE 0 END) AS total_skips,
       SUM(CASE WHEN e.kind="play" AND e.`count`>0 AND e.time_source!="scan" THEN 1 ELSE 0 END) AS timed_plays,
       COUNT(DISTINCT CASE WHEN e.kind="play" THEN t.canonical_key END) AS unique_tracks,
       SUM(CASE WHEN e.kind="play" THEN e.`count` * IFMISSINGORNULL(t.duration,0) ELSE 0 END) AS total_time
FROM records e JOIN tracks t ON KEYS e.track_key
WHERE e.user_id=$user AND e.kind IN ["play","skip"] AND e.occurred_at>=$from AND e.occurred_at<$to AND e.`count`>0;

-- Top songs (most skipped: e.kind="skip")
SELECT c.name, c.artist, SUM(e.`count`) AS plays
FROM records e JOIN tracks t ON KEYS e.track_key JOIN tracks c ON KEYS t.canonical_key
WHERE e.user_id=$user AND e.kind="play" AND e.occurred_at>=$from AND e.occurred_at<$to AND e.`count`>0
GROUP BY META(c).id, c.name, c.artist
ORDER BY SUM(e.`count`) DESC, c.name LIMIT $limit;

-- Top artists (genres: replace c.artist with c.genre)
SELECT c.artist, SUM(e.`count`) AS plays
FROM records e JOIN tracks t ON KEYS e.track_key JOIN tracks c ON KEYS t.canonical_key
WHERE e.user_id=$user AND e.kind="play" AND e.occurred_at>=$from AND e.occurred_at<$to AND e.`count`>0
  AND c.artist IS NOT NULL
GROUP BY c.artist
ORDER BY SUM(e.`count`) DESC, c.artist LIMIT $limit;

-- Top albums
SELECT MIN(c.album) AS album, MIN(c.album_artist_group) AS artist, SUM(e.`count`) AS plays
FROM records e JOIN tracks t ON KEYS e.track_key JOIN tracks c ON KEYS t.canonical_key
WHERE e.user_id=$user AND e.kind="play" AND e.occurred_at>=$from AND e.occurred_at<$to AND e.`count`>0
  AND c.album_key IS NOT NULL
GROUP BY c.album_key
ORDER BY SUM(e.`count`) DESC, MIN(c.album) LIMIT $limit;

-- New discoveries
SELECT RAW COUNT(DISTINCT canonical_key) FROM tracks
WHERE type="track" AND user_id=$user AND date_added>=$from AND date_added<$to;

-- Database stats
SELECT RAW COUNT(*) FROM tracks WHERE type="track" AND user_id=$user AND date_added IS NOT MISSING;
SELECT RAW COUNT(*) FROM uploads WHERE type="upload" AND user_id=$user AND library_id IS NOT MISSING;
SELECT MIN(occurred_at) AS earliest, MAX(occurred_at) AS latest
FROM records WHERE user_id=$user AND kind="play" AND occurred_at IS NOT MISSING;
```

Tests for #4: two artists with an album of the same title stay separate; a compilation with several artists and no album artist is one album. Run `EXPLAIN` on each query and confirm it uses the intended index.

## 6. Raw retention and rebuild

A raw payload is split into gzipped binary chunks of 5,000 tracks. One whole document could exceed the [20 MB document limit](https://docs.couchbase.com/server/current/learn/clusters-and-availability/size-limitations.html): at an estimated 500 bytes per track that happens near 40,000 tracks. Compression is done by the backend because Couchbase documents [compression as Enterprise-only](https://docs.couchbase.com/server/current/learn/buckets-memory-and-storage/compression.html).

Estimated size, assuming gzip shrinks the JSON about 5 times (measure with real data):

| Library | One snapshot (raw / gzip) | Scans | Held over 6 months |
|---|---|---|---|
| 10,000 tracks | 5 MB / 1 MB | daily | 0.2 GB |
| 10,000 tracks | 5 MB / 1 MB | hourly | 4.4 GB |
| 50,000 tracks | 25 MB / 5 MB | daily | 0.9 GB |
| 50,000 tracks | 25 MB / 5 MB | hourly | 22 GB |

**Retention** uses Couchbase document expiry (TTL), so there is no cleanup job. Each `raw::` chunk is written with an expiry of 183 days (configurable). Upload headers are small and do not expire, so upload history and stats stay complete. The expiry is set per document, not on the collection, so headers are unaffected.

Records are far smaller: there is at most one per play or skip, so 20,000 a year at about 600 bytes is at most about 12 MB. They do not expire.

**Rebuild** (after the delta logic changes) can only reach back as far as the raw uploads. Take the oldest complete upload that still has all its chunks as the starting point: keep records from uploads up to and including it, delete later ones, reset `state` from its counts (keeping each track's highest `epoch`), then replay the later uploads in `collected_at` order. Tracks, aliases and manual merges are kept, so IDs are stable. Records older than the starting point stay as first calculated. Reports are incomplete while it runs. Back up first.

## 7. Bootstrap and migrations

The cluster already exists, with the Data, Index and Query services and memory quotas set up. A local development container needs the same initialisation first. The backend then runs, before serving requests:

1. Wait for the cluster to be ready, retrying with a time limit. Exit with a clear message on bad credentials or missing permissions. Creating buckets needs Full Admin, one of the [three roles in Community Edition](https://docs.couchbase.com/server/current/introduction/editions.html).
2. Create the bucket if missing: Couchbase type, **0 replicas** (the default of 1 [breaks durable writes on a single node](https://docs.couchbase.com/server/current/learn/data/transactions.html)), flush disabled, storage backend set explicitly to Couchstore (8.0 defaults to Magma, which Community Edition does not have).
3. Create the `app` scope and `meta` collection if missing.
4. Take `migration_lock` (insert; take over by CAS if older than 10 minutes).
5. Apply migrations above the version in `layout`, then release the lock.

Migrations are numbered Python functions, like DigiScript's Alembic revisions. Migration 1 creates the other collections and all indexes. Each must be safe to re-run; `layout` (`{"version":1,"applied":[...]}`) is updated after each. Retry while new collections are still propagating, and wait for indexes to be online. If the stored version is newer than the code, refuse to start.

- New field: readers tolerate its absence, or a migration backfills it.
- Changed index: create under a new name, build, then drop the old one.
- Changed delta logic: bump `calc_version` and rebuild.

## 8. Community Edition and the NAS

| Limit | Effect here |
|---|---|
| [Up to 5 nodes, 4 query cores per node, no XDCR, index replicas, partitioned indexes or Backup Service](https://docs.couchbase.com/server/current/introduction/editions.html) | Fine for one node. Back up with `cbbackupmgr`. Get legal advice on the licence before running a hosted service. |
| [Couchstore only (no Magma)](https://docs.couchbase.com/server/current/learn/buckets-memory-and-storage/storage-engines.html), 100 MiB minimum bucket quota | Fine at this size. |
| [Standard index storage only, on ForestDB](https://docs.couchbase.com/server/current/learn/services-and-indexes/indexes/storage-modes.html) | Keep the index set small. |
| [No compression](https://docs.couchbase.com/server/current/learn/buckets-memory-and-storage/compression.html) | Gzip raw payloads in the backend. |

**Memory.** [Production minimum is 4 GiB of RAM and 2 cores](https://docs.couchbase.com/server/current/install/pre-install.html); the [Data and Index services need at least 256 MB of quota each](https://docs.couchbase.com/server/current/install/sizing-general.html), and Query needs none. Suggested starting point: Data 1024 MB (bucket 768 MB), Index 512 MB, container limit 4 GiB, on a NAS with 8 GiB or more. These are starting figures, not measurements.

**CPU.** On x86, [8.0 and later need x86-64-v3 (AVX2)](https://docs.couchbase.com/server/current/install/pre-install.html), which many low-power NAS processors lack. [7.6 needs only SSE4.2](https://docs.couchbase.com/server/7.6/install/pre-install.html). The official [`community` images are published for amd64 and arm64](https://hub.docker.com/_/couchbase/tags). Pin an exact tag.

## 9. Proposed changes to the upload format

None is needed to start. The format is unchanged above.

- **P1 (deferred: the format is fixed at version 1):** add `library_track_count` (what Music reports before the scan), so partial scans can be detected. Sent with `schema_version` 2.
- **P2:** define `media_kind` values, so reports can exclude podcasts and audiobooks. Until then nothing is filtered.
- **P3:** define the listener batch format when the spike finishes; section 4 assumes `event_id` is a client-generated UUID that is kept across retries.

## 10. Open decisions

| # | Decision | Recommendation |
|---|---|---|
| 1 | Do two Macs on one iCloud library report the same persistent ID and the same metadata? | Deferred: one Mac for now. Test before adding a second. |
| 2 | Add `library_track_count` (P1)? | Deferred. #7 was built against version 1, so every upload is taken as complete. |
| 3 | When is a falling count a real reset? | Two complete snapshots from the same device, as above. |
| 4 | How long to keep raw snapshots? | Decided: 6 months, expired by TTL. |
| 5 | Is `played_date` the time of play for plays made on other devices? | Treat it as such, and check with manual test 4 of the capture spike (#17) before relying on it. |
| 6 | Couchbase version | Decided: the existing Couchbase 8 cluster. Develop and test against 8.0.x. |
| 7 | Who initialises the Couchbase node? | Decided: the cluster already exists. The backend manages the bucket and everything below it. |
| 8 | Exclude skips and podcasts from "listening time"? | Skips yes (as above). Podcasts once P2 is settled. |
| 9 | Several backend instances for a hosted service | Not now. It needs a per-user processing lock in `meta`. |
