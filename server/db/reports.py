"""The report queries of docs/data-model.md section 5."""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from schemas.upload import format_utc


ALL_TIME = ("0000-01-01T00:00:00Z", "9999-12-31T23:59:59Z")

_PLAYS = (
    "FROM records e JOIN tracks t ON KEYS e.track_key "
    "JOIN tracks c ON KEYS t.canonical_key "
    "WHERE e.user_id=$user AND e.kind=$kind AND e.occurred_at>=$from "
    "AND e.occurred_at<$to AND e.`count`>0 "
)

OVERVIEW = (
    'SELECT SUM(CASE WHEN e.kind="play" THEN e.`count` ELSE 0 END) AS total_plays, '
    'SUM(CASE WHEN e.kind="skip" THEN e.`count` ELSE 0 END) AS total_skips, '
    'SUM(CASE WHEN e.kind="play" AND e.`count`>0 AND e.time_source!="scan" '
    "THEN 1 ELSE 0 END) AS timed_plays, "
    'COUNT(DISTINCT CASE WHEN e.kind="play" THEN t.canonical_key END) AS unique_tracks, '
    'SUM(CASE WHEN e.kind="play" THEN e.`count` * IFMISSINGORNULL(t.duration,0) '
    "ELSE 0 END) AS total_time "
    "FROM records e JOIN tracks t ON KEYS e.track_key "
    'WHERE e.user_id=$user AND e.kind IN ["play","skip"] AND e.occurred_at>=$from '
    "AND e.occurred_at<$to AND e.`count`>0"
)

TOP_TRACKS = (
    "SELECT c.name, c.artist, SUM(e.`count`) AS plays "
    + _PLAYS
    + "GROUP BY META(c).id, c.name, c.artist "
    "ORDER BY SUM(e.`count`) DESC, c.name LIMIT $limit"
)

_TOP_FIELD = (
    "SELECT c.{field}, SUM(e.`count`) AS plays "
    + _PLAYS
    + "AND c.{field} IS NOT NULL GROUP BY c.{field} "
    "ORDER BY SUM(e.`count`) DESC, c.{field} LIMIT $limit"
)
TOP_ARTISTS = _TOP_FIELD.format(field="artist")
TOP_GENRES = _TOP_FIELD.format(field="genre")

TOP_ALBUMS = (
    "SELECT MIN(c.album) AS album, MIN(c.album_artist_group) AS artist, "
    "SUM(e.`count`) AS plays "
    + _PLAYS
    + "AND c.album_key IS NOT NULL GROUP BY c.album_key "
    "ORDER BY SUM(e.`count`) DESC, MIN(c.album) LIMIT $limit"
)

NEW_DISCOVERIES = (
    "SELECT RAW COUNT(DISTINCT canonical_key) FROM tracks "
    'WHERE type="track" AND user_id=$user AND date_added>=$from AND date_added<$to'
)

TRACK_COUNT = (
    "SELECT RAW COUNT(*) FROM tracks "
    'WHERE type="track" AND user_id=$user AND date_added IS NOT MISSING'
)
UPLOAD_COUNT = (
    "SELECT RAW COUNT(*) FROM uploads "
    'WHERE type="upload" AND user_id=$user AND library_id IS NOT MISSING'
)
PLAY_RANGE = (
    "SELECT MIN(occurred_at) AS earliest, MAX(occurred_at) AS latest "
    'FROM records WHERE user_id=$user AND kind="play" AND occurred_at IS NOT MISSING'
)


def utc_range(timezone: str, first: date | None = None, last: date | None = None):
    """
    Turn inclusive calendar dates in the user's timezone into [start, end) UTC
    instants. A missing date leaves that side open.
    """
    zone = ZoneInfo(timezone)

    def midnight(day):
        return format_utc(datetime.combine(day, time(), tzinfo=zone))

    return (
        midnight(first) if first else ALL_TIME[0],
        midnight(last + timedelta(days=1)) if last else ALL_TIME[1],
    )


def overview(store, user_id, start, end) -> dict:
    row = store.query(OVERVIEW, user=user_id, **{"from": start, "to": end})[0]
    # Sums over no rows are null
    return {key: value or 0 for key, value in row.items()}


def _top(store, statement, user_id, start, end, size, kind="play"):
    return store.query(
        statement, user=user_id, **{"from": start, "to": end}, limit=size, kind=kind
    )


def top_songs(store, user_id, start, end, limit=10):
    return _top(store, TOP_TRACKS, user_id, start, end, limit)


def most_skipped(store, user_id, start, end, limit=5):
    rows = _top(store, TOP_TRACKS, user_id, start, end, limit, kind="skip")
    return [
        {"name": r.get("name"), "artist": r.get("artist"), "skips": r["plays"]}
        for r in rows
    ]


def top_artists(store, user_id, start, end, limit=10):
    return _top(store, TOP_ARTISTS, user_id, start, end, limit)


def top_albums(store, user_id, start, end, limit=10):
    return _top(store, TOP_ALBUMS, user_id, start, end, limit)


def top_genres(store, user_id, start, end, limit=5):
    return _top(store, TOP_GENRES, user_id, start, end, limit)


def new_discoveries(store, user_id, start, end) -> int:
    return store.query(NEW_DISCOVERIES, user=user_id, **{"from": start, "to": end})[0]


def database_stats(store, user_id) -> dict:
    return {
        "tracks": store.query(TRACK_COUNT, user=user_id)[0],
        "uploads": store.query(UPLOAD_COUNT, user=user_id)[0],
        **store.query(PLAY_RANGE, user=user_id)[0],
    }


def wrapped(store, user_id, start, end, limit=10) -> dict:
    period = (store, user_id, start, end)
    return {
        "overview": overview(*period),
        "top_songs": top_songs(*period, limit),
        "top_artists": top_artists(*period, limit),
        "top_albums": top_albums(*period, limit),
        "top_genres": top_genres(*period),
        "most_skipped": most_skipped(*period),
        "new_discoveries": new_discoveries(*period),
    }
