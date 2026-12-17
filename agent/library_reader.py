"""
Bulk, read-only reader for the Apple Music library.

One JXA script asks Music for each property of every track at once and returns
the columns as JSON. All validation and type conversion happens here in Python.
"""

import json
import logging
import os
import subprocess
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
SOURCE = "apple_music"
MAX_RETRIES = 5
RETRY_BASE_SECONDS = 30
RETRY_MAX_SECONDS = 5 * 60
DEFAULT_DEVICE_ID_PATH = (
    Path.home() / "Library" / "Application Support" / "AppleWrapped" / "device_id"
)
LIBRARY_TRACKS = "Application('Music').libraryPlaylists[0].tracks"
# Asking whether an application is running does not launch it
MUSIC_RUNNING = "Application('Music').running()"
OSASCRIPT_TIMEOUT_SECONDS = 10 * 60


class LibraryReadError(RuntimeError):
    """The library could not be read reliably"""


class LibraryChangedError(LibraryReadError):
    """The library changed while it was being read"""


class MusicNotRunningError(LibraryReadError):
    """Music is not running, and reading it would launch it"""

    def __init__(self):
        super().__init__("Music is not running")


class AutomationPermissionError(LibraryReadError):
    """macOS has not allowed this program to control Music"""

    def __init__(self):
        super().__init__(
            "No permission to read the Music library. Allow it in System Settings > "
            "Privacy & Security > Automation, by enabling Music for the program "
            "that runs this command"
        )


def _text(value):
    return value or None


def _as_is(value):
    return value


def _integer(value):
    return None if value is None else int(value)


def _nonzero_integer(value):
    # Music reports 0 for an unset year, track number or disc number
    return int(value) if value else None


def _number(value):
    return None if value is None else float(value)


def _date(milliseconds):
    """Convert milliseconds since the Unix epoch to ISO 8601 UTC"""
    if milliseconds is None:
        return None
    moment = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(
        milliseconds=milliseconds
    )
    return _iso_utc(moment)


def _iso_utc(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


# Output key -> (Music scripting property, converter), in upload format order
FIELDS = {
    "persistent_id": ("persistentID", _text),
    "name": ("name", _text),
    "artist": ("artist", _text),
    "album_artist": ("albumArtist", _text),
    "album": ("album", _text),
    "compilation": ("compilation", _as_is),
    "genre": ("genre", _text),
    "year": ("year", _nonzero_integer),
    "duration": ("duration", _number),
    "track_number": ("trackNumber", _nonzero_integer),
    "disc_number": ("discNumber", _nonzero_integer),
    "media_kind": ("mediaKind", _text),
    "date_added": ("dateAdded", _date),
    "played_count": ("playedCount", _integer),
    "skipped_count": ("skippedCount", _integer),
    "played_date": ("playedDate", _date),
    "skipped_date": ("skippedDate", _date),
    "rating": ("rating", _integer),
    "favorited": ("favorited", _as_is),
    "disliked": ("disliked", _as_is),
}

# The run fails if these cannot be read. Any other unreadable property is null.
REQUIRED_COLUMNS = ("name", "played_count", "skipped_count")
# These must also have a value for every track
REQUIRED_VALUES = ("persistent_id", "played_count", "skipped_count")

# Only reads properties: nothing here may modify the library or control playback
_JXA_TEMPLATE = r"""
function readLibrary(tracks, fields, required) {
  const ids = tracks.persistentID();
  const columns = {};
  const unreadable = [];
  for (const [key, property] of fields) {
    try {
      columns[key] = tracks[property]().map(
        (v) => (v instanceof Date ? v.getTime() : v));
    } catch (e) {
      // -1728: can't get object, -1700: can't convert type
      if (required.includes(key) || ![-1728, -1700].includes(e.errorNumber)) {
        throw e;
      }
      unreadable.push(key);
    }
  }
  return {ids, columns, unreadable, ids_after: tracks.persistentID()};
}

function run() {
  // Checked first: any other request to Music would launch it
  if (!(__RUNNING__)) return JSON.stringify({not_running: true});
  const result = readLibrary(__TRACKS__, __FIELDS__, __REQUIRED__);
  // Pure ASCII output, so decoding does not depend on the locale
  return JSON.stringify(result).replace(
    /[\u007f-\uffff]/g,
    (c) => '\\u' + c.charCodeAt(0).toString(16).padStart(4, '0'));
}
"""


def _build_script(tracks_expression=LIBRARY_TRACKS, running_expression=MUSIC_RUNNING):
    fields = [
        [key, prop] for key, (prop, _) in FIELDS.items() if key != "persistent_id"
    ]
    return (
        _JXA_TEMPLATE.replace("__FIELDS__", json.dumps(fields))
        .replace("__REQUIRED__", json.dumps(REQUIRED_COLUMNS))
        .replace("__RUNNING__", running_expression)
        .replace("__TRACKS__", tracks_expression)
    )


def _is_music_running():
    """Check the process list, which cannot launch Music"""
    try:
        result = subprocess.run(
            ["/usr/bin/pgrep", "-x", "-U", str(os.getuid()), "Music"],
            capture_output=True,
        )
    except OSError as e:
        raise LibraryReadError(f"Could not run pgrep: {e}") from e

    # pgrep exits with 1 when nothing matches, and higher on errors
    if result.returncode > 1:
        raise LibraryReadError(f"pgrep failed with exit code {result.returncode}")
    return result.returncode == 0


def _run_script(script):
    """Run a JXA script and return its decoded JSON output"""
    try:
        result = subprocess.run(
            ["osascript", "-l", "JavaScript", "-e", script],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=OSASCRIPT_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as e:
        raise LibraryReadError("osascript timed out") from e
    except OSError as e:
        raise LibraryReadError(f"Could not run osascript: {e}") from e

    if result.returncode != 0:
        # Apple Event error numbers: not permitted, consent needed, not running
        if "(-1743)" in result.stderr or "(-1744)" in result.stderr:
            raise AutomationPermissionError
        if "(-600)" in result.stderr:
            raise MusicNotRunningError
        raise LibraryReadError(
            f"osascript failed with exit code {result.returncode}: "
            f"{result.stderr.strip()}"
        )

    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as e:
        raise LibraryReadError("osascript did not return valid JSON") from e


def handle_library_changed(attempt: int) -> bool:
    """
    Wait and retry when the library changed while it was being read.

    Each property is fetched by its own Apple Event, so if tracks are added,
    removed or reordered in between, values can be attributed to the wrong
    track. The data from that attempt is always discarded.

    Retries up to MAX_RETRIES times, doubling the wait each time (30s, 1m, 2m,
    4m, then the 5 minute cap) to give a sync or bulk import time to settle.

    Note that only changes to the set or order of tracks are detected. A play
    count or other value changing mid-read is not.

    Args:
        attempt: Number of the read that just failed, starting at 1

    Returns:
        True to read the library again, False to fail the run
    """
    if attempt > MAX_RETRIES:
        return False

    delay = min(RETRY_BASE_SECONDS * 2 ** (attempt - 1), RETRY_MAX_SECONDS)
    logger.info(f"Retrying library read in {delay}s ({attempt}/{MAX_RETRIES})")
    time.sleep(delay)
    return True


def _read_columns():
    """Read the library, retrying as directed until a consistent read succeeds"""
    script = _build_script()
    attempt = 1

    while True:
        # Checked on every attempt: Music may have quit while waiting to retry
        if not _is_music_running():
            raise MusicNotRunningError
        data = _run_script(script)
        if data.get("not_running"):
            raise MusicNotRunningError
        ids = data["ids"]
        lengths_match = all(len(c) == len(ids) for c in data["columns"].values())

        if lengths_match and data["ids_after"] == ids:
            return data

        # Counts only: identifiers must not end up in logs
        detail = (
            f"{len(ids)} tracks at the start, {len(data['ids_after'])} at the end, "
            f"column lengths {'match' if lengths_match else 'differ'}"
        )
        logger.warning(f"Library changed during read (attempt {attempt}): {detail}")

        if not handle_library_changed(attempt):
            raise LibraryChangedError(
                f"Library changed during read, giving up after attempt {attempt}: "
                f"{detail}"
            )
        attempt += 1


def get_device_id(path=DEFAULT_DEVICE_ID_PATH):
    """Return this device's random UUID, creating and saving it on first use"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    try:
        with path.open("x") as f:
            f.write(f"{uuid.uuid4()}\n")
    except FileExistsError:
        pass

    try:
        return str(uuid.UUID(path.read_text().strip()))
    except ValueError as e:
        raise LibraryReadError(f"Invalid device ID in {path}") from e


def read_library(device_id=None, device_id_path=DEFAULT_DEVICE_ID_PATH):
    """
    Read every track in the library and return it in the upload format

    Args:
        device_id: Identifier for this device. Loaded from device_id_path
            (and generated on first use) if not given.
        device_id_path: Where the generated device ID is persisted

    Raises:
        MusicNotRunningError: if Music is not running. It is never launched.
        AutomationPermissionError: if macOS does not allow reading Music
        LibraryReadError: if the library could not be read reliably
    """
    if device_id is None:
        device_id = get_device_id(device_id_path)

    data = _read_columns()
    collected_at = _iso_utc(datetime.now(timezone.utc))

    ids = data["ids"]
    columns = {**data["columns"], "persistent_id": ids}

    if data["unreadable"]:
        logger.warning(
            f"Unreadable properties, saved as null: {', '.join(data['unreadable'])}"
        )
        for key in data["unreadable"]:
            columns[key] = [None] * len(ids)

    converted = {
        key: [convert(value) for value in columns[key]]
        for key, (_, convert) in FIELDS.items()
    }

    for key in REQUIRED_VALUES:
        missing = converted[key].count(None)
        if missing:
            raise LibraryReadError(f"{missing} tracks have no {key}")

    return {
        "schema_version": SCHEMA_VERSION,
        "collected_at": collected_at,
        "device_id": device_id,
        "source": SOURCE,
        "tracks": [
            dict(zip(converted, values, strict=True))
            for values in zip(*converted.values(), strict=True)
        ],
    }
