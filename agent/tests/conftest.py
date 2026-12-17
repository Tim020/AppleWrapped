"""
Keep tests away from the real system: no test may start launchctl, pgrep or an
osascript that talks to Music.
"""

import subprocess

import pytest


REAL_RUN = subprocess.run


def _guarded_run(command, *args, **kwargs):
    # The JXA tests run osascript against made-up objects only
    if command[0] == "osascript" and "Application(" not in command[-1]:
        return REAL_RUN(command, *args, **kwargs)
    raise AssertionError(f"A test tried to run {command[0]}")


@pytest.fixture(autouse=True)
def no_real_processes(monkeypatch):
    monkeypatch.setattr(subprocess, "run", _guarded_run)
