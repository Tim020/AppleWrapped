from datetime import date

import pytest

from db import reports
from test.fixtures import Listener, at, track


def period(listener):
    return listener.store, listener.user_id, *reports.ALL_TIME


def play_twice(listener, tracks):
    """Baseline at zero, then everything played as many times as given"""
    listener.upload(
        at(1), [{**t, "played_count": 0, "skipped_count": 0} for t in tracks]
    )
    listener.upload(at(2), tracks)


def test_albums_with_the_same_title_stay_separate(store):
    listener = Listener(store)
    play_twice(
        listener,
        [
            track(1, artist="First Band", album="Home", played_count=3),
            track(2, artist="Second Band", album="Home", played_count=2),
        ],
    )

    assert reports.top_albums(*period(listener)) == [
        {"album": "Home", "artist": "First Band", "plays": 3},
        {"album": "Home", "artist": "Second Band", "plays": 2},
    ]


def test_compilation_without_album_artist_is_one_album(store):
    listener = Listener(store)
    shared = {"album": "Summer Mix", "compilation": True}
    play_twice(
        listener,
        [
            track(1, artist="First Band", played_count=1, **shared),
            track(2, artist="Second Band", played_count=2, **shared),
        ],
    )

    assert reports.top_albums(*period(listener)) == [
        {"album": "Summer Mix", "artist": "Various Artists", "plays": 3}
    ]


def test_wrapped_report(store):
    listener = Listener(store)
    play_twice(
        listener,
        [
            track(1, played_count=3, played_date=at(1, 23), duration=100.0),
            track(2, played_count=1, skipped_count=4, genre=None),
        ],
    )

    result = reports.wrapped(*period(listener))

    assert result["overview"] == {
        "total_plays": 4,
        "total_skips": 4,
        "timed_plays": 1,
        "unique_tracks": 2,
        "total_time": 500,
    }
    assert [s["name"] for s in result["top_songs"]] == ["Song 1", "Song 2"]
    assert result["top_artists"] == [{"artist": "The Example Band", "plays": 4}]
    assert result["top_genres"] == [{"genre": "Indie", "plays": 3}]
    assert result["most_skipped"] == [
        {"name": "Song 2", "artist": "The Example Band", "skips": 4}
    ]
    assert reports.database_stats(store, listener.user_id) == {
        "tracks": 2,
        "uploads": 2,
        "earliest": at(1, 23),
        "latest": at(2),
    }


def test_date_range_bounds_and_empty_report(store):
    listener = Listener(store)
    play_twice(listener, [track(1, played_count=2)])

    outside = reports.wrapped(store, listener.user_id, at(3), at(4))
    inside = reports.wrapped(store, listener.user_id, at(2), at(3))

    assert outside["overview"]["total_plays"] == 0
    assert outside["top_songs"] == []
    assert inside["overview"]["total_plays"] == 2
    added = ("2025-11-02T00:00:00Z", "2025-11-03T00:00:00Z")
    assert reports.new_discoveries(store, listener.user_id, *added) == 1


@pytest.mark.parametrize(
    "timezone,expected",
    [
        ("UTC", ("2026-07-01T00:00:00Z", "2026-08-01T00:00:00Z")),
        ("Europe/London", ("2026-06-30T23:00:00Z", "2026-07-31T23:00:00Z")),
    ],
)
def test_calendar_dates_use_the_users_timezone(timezone, expected):
    assert reports.utc_range(timezone, date(2026, 7, 1), date(2026, 7, 31)) == expected


@pytest.mark.parametrize(
    "statement,index",
    [
        (reports.OVERVIEW, "ix_records_time"),
        (reports.TOP_TRACKS, "ix_records_time"),
        (reports.TOP_ARTISTS, "ix_records_time"),
        (reports.TOP_GENRES, "ix_records_time"),
        (reports.TOP_ALBUMS, "ix_records_time"),
        (reports.NEW_DISCOVERIES, "ix_tracks_added"),
        (reports.TRACK_COUNT, "ix_tracks_added"),
        (reports.UPLOAD_COUNT, "ix_uploads"),
        (reports.PLAY_RANGE, "ix_records_"),
    ],
)
def test_queries_use_the_intended_index(store, statement, index):
    plan = store.query(
        f"EXPLAIN {statement}",
        user="u",
        kind="play",
        limit=10,
        **{"from": at(1), "to": at(2)},
    )

    assert f"'index': '{index}" in str(plan)
    assert "PrimaryScan" not in str(plan)
