#!/usr/bin/env python3
"""
Tests that the old CLI can store what the reader returns. All library data here
is made up, and no test talks to the Music app.
"""

from unittest.mock import patch

from agent import library_reader
from agent.tests.test_library_reader import DEVICE_ID, completed, make_raw
from app import tracker


def test_collected_tracks_can_be_stored(sqlite_backend):
    data = make_raw()
    data["columns"]["name"] = ["", "Named"]
    data["columns"]["rating"] = [None, 60]

    with (
        patch.object(library_reader.subprocess, "run", return_value=completed(data)),
        patch.object(library_reader, "get_device_id", return_value=DEVICE_ID),
        patch.object(library_reader, "_is_music_running", return_value=True),
    ):
        tracks, duration = tracker.collect_library_snapshot()

    snapshot_id = tracker.store_snapshot(sqlite_backend, tracks, duration)

    stored = sqlite_backend.get_track("0000000000000001")
    assert stored["name"] == ""
    assert stored["date_added"] == "1970-01-01T00:00:00Z"
    assert stored["location"] is None
    history = sqlite_backend.get_play_history_for_snapshot(snapshot_id)
    assert sorted(h["rating"] for h in history) == [0, 60]
    assert {h["played_date"] for h in history} == {"2000-01-02T03:04:05Z"}
