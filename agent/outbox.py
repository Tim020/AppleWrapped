"""Scans waiting to be uploaded, one gzipped JSON file each"""

import gzip
import json
import os
import uuid
from datetime import datetime, timezone

from agent.files import private_dir, write_private


SUFFIX = ".json.gz"


class Outbox:
    def __init__(self, directory, rejected_directory):
        self.directory = directory
        self.rejected_directory = rejected_directory

    def add(self, payload):
        """Save a scan. The file holds exactly the bytes that will be sent."""
        # Names sort by the time they were queued
        queued = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        path = self.directory / f"{queued}-{uuid.uuid4().hex[:8]}{SUFFIX}"
        write_private(path, gzip.compress(json.dumps(payload).encode()))
        return path

    def pending(self):
        """Queued files, oldest first"""
        return sorted(self.directory.glob(f"*{SUFFIX}"))

    def rejected(self):
        return sorted(self.rejected_directory.glob(f"*{SUFFIX}"))

    def reject(self, path):
        private_dir(self.rejected_directory)
        os.replace(path, self.rejected_directory / path.name)
