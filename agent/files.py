"""Where the agent keeps its files, and how it writes private ones"""

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path


LABEL = "com.applewrapped.agent"


@dataclass(frozen=True)
class Paths:
    home: Path

    @property
    def root(self):
        return self.home / "Library" / "Application Support" / "AppleWrapped"

    @property
    def device_id(self):
        return self.root / "device_id"

    @property
    def config(self):
        return self.root / "config.json"

    @property
    def state(self):
        return self.root / "state.json"

    @property
    def lock(self):
        return self.root / "run.lock"

    @property
    def outbox(self):
        return self.root / "outbox"

    @property
    def rejected(self):
        return self.root / "rejected"

    @property
    def app(self):
        """Copy of the code that the LaunchAgent runs"""
        return self.root / "app"

    @property
    def logs(self):
        return self.home / "Library" / "Logs" / "AppleWrapped"

    @property
    def plist(self):
        return self.home / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def private_dir(path):
    """Create a directory that only this user can open"""
    path.mkdir(parents=True, exist_ok=True)
    path.chmod(0o700)


def write_private(path, data):
    """Atomically replace a file with one that only this user can read"""
    private_dir(path.parent)
    # mkstemp creates the file with mode 0600
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
