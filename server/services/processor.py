"""One background thread that processes stored uploads in order."""

import threading

from aw_server.logger import get_logger


_IDLE_SECONDS = 60
_MAX_BACKOFF_SECONDS = 300


class Processor:
    def __init__(self, ingest):
        self.ingest = ingest
        self._wake = threading.Event()
        self._stopping = threading.Event()
        self._thread = None

    def start(self):
        """Also resumes anything left unprocessed by an earlier run"""
        self._wake.set()
        self._thread = threading.Thread(target=self._run, name="processor", daemon=True)
        self._thread.start()

    def stop(self):
        self._stopping.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=30)

    def notify(self):
        self._wake.set()

    def drain(self) -> bool:
        """
        Process everything pending. A user whose upload fails is skipped, so
        their later uploads are never processed ahead of it. Return False if any
        failed.
        """
        failed = set()
        while not self._stopping.is_set():
            todo = [(k, u) for k, u in self.ingest.pending() if u not in failed]
            if not todo:
                break
            key, user_id = todo[0]
            try:
                self.ingest.process(key)
            except Exception:
                get_logger().exception("Processing an upload failed; will retry")
                failed.add(user_id)
        return not failed

    def _run(self):
        delay = _IDLE_SECONDS
        backoff = 5
        while not self._stopping.is_set():
            self._wake.wait(delay)
            self._wake.clear()
            try:
                succeeded = self.drain()
            except Exception:
                get_logger().exception("Could not read pending uploads")
                succeeded = False
            if succeeded:
                delay, backoff = _IDLE_SECONDS, 5
            else:
                delay, backoff = backoff, min(backoff * 2, _MAX_BACKOFF_SECONDS)
