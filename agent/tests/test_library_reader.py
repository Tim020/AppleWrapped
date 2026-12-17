#!/usr/bin/env python3
"""
Tests for the bulk library reader. All library data here is made up, and no test
talks to the Music app.
"""

import json
import shutil
import subprocess
import sys
import uuid
from unittest.mock import patch

import pytest

from agent import library_reader


DEVICE_ID = "00000000-0000-4000-8000-000000000000"
REAL_IS_MUSIC_RUNNING = library_reader._is_music_running


def make_raw(count=2, **overrides):
    """Raw script output for made-up tracks"""
    ids = [f"{i:016X}" for i in range(1, count + 1)]
    values = {
        "name": "Made-up Song \u00e9",
        "artist": "Nobody",
        "album_artist": "",
        "album": "Imaginary, Vol: 1",
        "compilation": False,
        "genre": "",
        "year": 0,
        "duration": 100,
        "track_number": 3,
        "disc_number": 0,
        "media_kind": "song",
        "date_added": 0,
        "played_count": 4,
        "skipped_count": 0,
        "played_date": 946_782_245_678,
        "skipped_date": None,
        "rating": 0,
        "favorited": True,
        "disliked": False,
    }
    data = {
        "ids": ids,
        "columns": {key: [value] * count for key, value in values.items()},
        "unreadable": [],
        "ids_after": list(ids),
    }
    data.update(overrides)
    return data


def completed(data=None, returncode=0, stdout=None, stderr=""):
    if stdout is None:
        stdout = json.dumps(data)
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


@pytest.fixture(autouse=True)
def music_running():
    """Never look at the real process list"""
    with patch.object(library_reader, "_is_music_running", return_value=True) as check:
        yield check


def read(*results):
    """Read the library with osascript returning each result in turn"""
    with patch.object(library_reader.subprocess, "run", side_effect=results) as run:
        payload = library_reader.read_library(device_id=DEVICE_ID)
    assert run.call_count == len(results)
    return payload


def short_column():
    data = make_raw()
    data["columns"]["artist"].pop()
    return data


def reordered_ids():
    data = make_raw()
    data["ids_after"].reverse()
    return data


def added_track():
    data = make_raw()
    data["ids_after"].append("F" * 16)
    return data


class TestUploadFormat:
    def test_payload(self):
        payload = read(completed(make_raw(count=1)))

        collected_at = payload.pop("collected_at")
        assert collected_at.endswith("Z")
        assert payload == {
            "schema_version": 1,
            "device_id": DEVICE_ID,
            "source": "apple_music",
            "tracks": [
                {
                    "persistent_id": "0000000000000001",
                    "name": "Made-up Song \u00e9",
                    "artist": "Nobody",
                    "album_artist": None,
                    "album": "Imaginary, Vol: 1",
                    "compilation": False,
                    "genre": None,
                    "year": None,
                    "duration": 100.0,
                    "track_number": 3,
                    "disc_number": None,
                    "media_kind": "song",
                    "date_added": "1970-01-01T00:00:00Z",
                    "played_count": 4,
                    "skipped_count": 0,
                    "played_date": "2000-01-02T03:04:05Z",
                    "skipped_date": None,
                    "rating": 0,
                    "favorited": True,
                    "disliked": False,
                }
            ],
        }

    def test_unreadable_property_is_null(self):
        data = make_raw()
        del data["columns"]["disliked"]
        data["unreadable"] = ["disliked"]

        payload = read(completed(data))

        assert [t["disliked"] for t in payload["tracks"]] == [None, None]

    @pytest.mark.parametrize("key", ["played_count", "skipped_count"])
    def test_missing_count_fails(self, key):
        data = make_raw()
        data["columns"][key][0] = None

        with pytest.raises(library_reader.LibraryReadError, match=key):
            read(completed(data))


class TestOsascriptErrors:
    def test_non_zero_exit(self):
        result = completed(returncode=1, stdout="", stderr="made-up failure")

        with pytest.raises(library_reader.LibraryReadError, match="made-up failure"):
            read(result)

    def test_invalid_json(self):
        with pytest.raises(library_reader.LibraryReadError, match="valid JSON"):
            read(completed(stdout="nonsense"))

    def test_osascript_missing(self):
        with pytest.raises(library_reader.LibraryReadError, match="Could not run"):
            read(FileNotFoundError("osascript"))


@pytest.mark.parametrize("changed", [short_column, reordered_ids, added_track])
class TestLibraryChanged:
    def test_policy_declines(self, changed):
        with patch.object(
            library_reader, "handle_library_changed", return_value=False
        ) as policy:
            with pytest.raises(library_reader.LibraryChangedError):
                read(completed(changed()))

        policy.assert_called_once_with(1)

    def test_policy_retries(self, changed):
        with patch.object(
            library_reader, "handle_library_changed", return_value=True
        ) as policy:
            payload = read(
                completed(changed()), completed(changed()), completed(make_raw())
            )

        assert [c.args for c in policy.call_args_list] == [(1,), (2,)]
        assert len(payload["tracks"]) == 2


class TestMusicAccess:
    def test_not_running_skips_osascript(self, music_running):
        music_running.return_value = False

        with pytest.raises(library_reader.MusicNotRunningError):
            read()

    def test_quit_between_retries(self, music_running):
        music_running.side_effect = [True, False]

        with patch.object(library_reader.time, "sleep"):
            with pytest.raises(library_reader.MusicNotRunningError):
                read(completed(reordered_ids()))

    def test_script_reports_not_running(self):
        with pytest.raises(library_reader.MusicNotRunningError):
            read(completed({"not_running": True}))

    def test_script_checks_music_is_running_by_default(self):
        script = library_reader._build_script()

        assert "if (!(Application('Music').running()))" in script

    @pytest.mark.parametrize(
        ("number", "error"),
        [
            (-1743, library_reader.AutomationPermissionError),
            (-1744, library_reader.AutomationPermissionError),
            (-600, library_reader.MusicNotRunningError),
        ],
    )
    def test_apple_event_errors(self, number, error):
        result = completed(returncode=1, stdout="", stderr=f"made-up ({number})")

        with pytest.raises(error):
            read(result)

    def test_timeout(self):
        with pytest.raises(library_reader.LibraryReadError, match="timed out"):
            read(subprocess.TimeoutExpired("osascript", 1))


@pytest.mark.parametrize(("code", "running"), [(0, True), (1, False)])
def test_process_check(code, running):
    # The autouse fixture replaces the module attribute, so call the original
    result = subprocess.CompletedProcess([], code, b"", b"")
    with patch.object(library_reader.subprocess, "run", return_value=result):
        assert REAL_IS_MUSIC_RUNNING() is running


class TestRetryPolicy:
    def test_backs_off_exponentially_up_to_the_cap(self):
        with patch.object(library_reader.time, "sleep") as sleep:
            results = [library_reader.handle_library_changed(n) for n in range(1, 7)]

        assert results == [True] * 5 + [False]
        assert [c.args[0] for c in sleep.call_args_list] == [30, 60, 120, 240, 300]

    def test_gives_up_after_five_retries(self):
        changing = [completed(reordered_ids()) for _ in range(6)]

        with patch.object(library_reader.time, "sleep"):
            with pytest.raises(library_reader.LibraryChangedError):
                read(*changing)


class TestDeviceId:
    def test_generated_once_and_persisted(self, tmp_path):
        path = tmp_path / "nested" / "device_id"

        first = library_reader.get_device_id(path)

        assert str(uuid.UUID(first)) == first
        assert library_reader.get_device_id(path) == first

    def test_invalid_file_fails(self, tmp_path):
        path = tmp_path / "device_id"
        path.write_text("not a uuid")

        with pytest.raises(library_reader.LibraryReadError):
            library_reader.get_device_id(path)


@pytest.mark.skipif(
    sys.platform != "darwin" or not shutil.which("osascript"),
    reason="needs macOS osascript",
)
class TestScript:
    """Run the real JXA against a fake track collection instead of Music"""

    FAKE_TRACKS = """(() => {
      const column = (value) => () => [value];
      const fail = (number) => () => {
        const e = new Error('made-up');
        e.errorNumber = number;
        throw e;
      };
      const tracks = {persistentID: column('000000000000000A')};
      for (const [key, property] of fields) tracks[property] = column(null);
      tracks.name = column('Caf\\u00e9 \\ud83c\\udfb5');
      tracks.playedDate = column(new Date(Date.UTC(2000, 0, 2, 3, 4, 5)));
      tracks.playedCount = column(1);
      tracks.skippedCount = column(0);
      OVERRIDES
      return tracks;
    })()"""

    def script(self, overrides="", running="true"):
        fake = self.FAKE_TRACKS.replace("OVERRIDES", overrides)
        script = library_reader._build_script("fakeTracks()", running)
        fields = json.dumps(
            [
                [k, p]
                for k, (p, _) in library_reader.FIELDS.items()
                if k != "persistent_id"
            ]
        )
        return f"function fakeTracks() {{ const fields = {fields}; return {fake}; }}\n{script}"

    def test_dates_and_unicode(self, monkeypatch):
        monkeypatch.setenv("TZ", "Pacific/Auckland")

        data = library_reader._run_script(self.script())

        assert data["columns"]["played_date"] == [946_782_245_000]
        assert data["columns"]["name"] == ["Caf\u00e9 \U0001f3b5"]

    def test_tracks_are_not_touched_if_music_is_not_running(self):
        script = self.script("throw new Error('touched');", running="false")

        assert library_reader._run_script(script) == {"not_running": True}

    def test_unreadable_optional_property(self):
        data = library_reader._run_script(self.script("tracks.disliked = fail(-1728);"))

        assert data["unreadable"] == ["disliked"]

    @pytest.mark.parametrize(
        "override",
        ["tracks.playedCount = fail(-1728);", "tracks.disliked = fail(-1712);"],
    )
    def test_other_failures_are_fatal(self, override):
        with pytest.raises(library_reader.LibraryReadError, match="made-up"):
            library_reader._run_script(self.script(override))
