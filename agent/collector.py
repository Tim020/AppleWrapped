"""One scheduled run: scan into the outbox, then upload what is queued"""

import fcntl
import json
import logging
from contextlib import contextmanager
from datetime import datetime, timezone

from agent import library_reader
from agent.files import private_dir, write_private
from agent.outbox import Outbox
from agent.upload import send_pending


logger = logging.getLogger(__name__)


@contextmanager
def _exclusive(path):
    """Yield False if another run holds the lock"""
    private_dir(path.parent)
    with path.open("a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True


def read_state(paths):
    try:
        return json.loads(paths.state.read_text())
    except (OSError, ValueError):
        return {}


def _scan(paths, outbox):
    """Queue one scan and return (outcome, message)"""
    try:
        payload = library_reader.read_library(device_id_path=paths.device_id)
        outbox.add(payload)
    except library_reader.MusicNotRunningError as e:
        logger.info(f"Skipped the scan: {e}")
        return "skipped", str(e)
    except library_reader.AutomationPermissionError as e:
        logger.error(str(e))
        return "no permission", str(e)
    except (library_reader.LibraryReadError, OSError) as e:
        logger.error(f"Scan failed: {e}")
        return "failed", str(e)

    message = f"Queued {len(payload['tracks'])} tracks"
    logger.info(message)
    return "ok", message


def run_once(config, paths):
    """Return True if nothing needs attention"""
    with _exclusive(paths.lock) as acquired:
        if not acquired:
            logger.warning("Another run is in progress")
            return True

        outbox = Outbox(paths.outbox, paths.rejected)
        scan, scan_message = _scan(paths, outbox)
        # Earlier scans are sent even when this one could not be made
        upload = send_pending(config, outbox)

        if upload.problem:
            logger.error(upload.message)
        logger.info(
            f"Uploaded {upload.sent}, rejected {upload.rejected}, "
            f"{len(outbox.pending())} still queued"
        )

        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        state = {
            "last_run": now,
            "scan": scan,
            "scan_message": scan_message,
            "upload": upload.problem or ("rejected" if upload.rejected else "ok"),
            "upload_message": upload.message,
            "last_upload": now if upload.sent else read_state(paths).get("last_upload"),
        }
        write_private(paths.state, json.dumps(state).encode())

        return scan in ("ok", "skipped") and not upload.problem and not upload.rejected
