"""Install and remove the per-user LaunchAgent that runs the collector"""

import os
import plistlib
import shutil
import subprocess
import time
from pathlib import Path

from agent.files import LABEL, private_dir


DEFAULT_INTERVAL_MINUTES = 60
BOOTSTRAP_ATTEMPTS = 5
PACKAGE_DIR = Path(__file__).resolve().parent


class LaunchAgentError(RuntimeError):
    """The LaunchAgent could not be installed or removed"""


def calendar_intervals(minutes):
    """
    StartCalendarInterval entries for running every so many minutes.

    Unlike StartInterval, which drops runs that fall during sleep, launchd runs
    a missed calendar job once when the Mac wakes.
    """
    if 0 < minutes < 60 and 60 % minutes == 0:
        return [{"Minute": minute} for minute in range(0, 60, minutes)]
    if minutes >= 60 and minutes % 60 == 0 and 1440 % minutes == 0:
        if minutes == 60:
            return [{"Minute": 0}]
        return [{"Hour": hour, "Minute": 0} for hour in range(0, 24, minutes // 60)]
    raise LaunchAgentError(
        "The interval must divide an hour (such as 15 or 30 minutes), or be a "
        "number of whole hours that divides a day (such as 60, 120 or 360)"
    )


def build_plist(paths, python, minutes):
    log = str(paths.logs / "launchd.log")
    return {
        "Label": LABEL,
        "ProgramArguments": [python, "-m", "agent", "run", "--scheduled"],
        "WorkingDirectory": str(paths.app),
        "StartCalendarInterval": calendar_intervals(minutes),
        "RunAtLoad": True,
        # Only what escapes the agent's own log, such as a failure to start
        "StandardOutPath": log,
        "StandardErrorPath": log,
    }


def _launchctl(*args):
    return subprocess.run(
        ["/bin/launchctl", *args], capture_output=True, encoding="utf-8"
    )


def _domain():
    return f"gui/{os.getuid()}"


def is_loaded(launchctl=_launchctl):
    return launchctl("print", f"{_domain()}/{LABEL}").returncode == 0


def install(paths, python, minutes=DEFAULT_INTERVAL_MINUTES, launchctl=_launchctl):
    """
    Copy the agent out of the checkout and schedule it. The copy keeps working if
    the checkout moves, and avoids the privacy protection on folders such as
    Documents, which a LaunchAgent cannot read without permission.
    """
    plist = build_plist(paths, python, minutes)
    if PACKAGE_DIR.is_relative_to(paths.app.resolve()):
        raise LaunchAgentError("Run install from the source checkout")

    # Fails harmlessly if it was not loaded
    launchctl("bootout", f"{_domain()}/{LABEL}")

    private_dir(paths.root)
    private_dir(paths.logs)
    shutil.rmtree(paths.app, ignore_errors=True)
    shutil.copytree(
        PACKAGE_DIR,
        paths.app / "agent",
        ignore=shutil.ignore_patterns("tests", "__pycache__", "*.md"),
    )

    paths.plist.parent.mkdir(parents=True, exist_ok=True)
    paths.plist.write_bytes(plistlib.dumps(plist))
    paths.plist.chmod(0o644)

    launchctl("enable", f"{_domain()}/{LABEL}")
    # bootstrap can fail for a moment while a previous copy is still unloading
    for attempt in range(1, BOOTSTRAP_ATTEMPTS + 1):
        result = launchctl("bootstrap", _domain(), str(paths.plist))
        if result.returncode == 0:
            return
        if attempt < BOOTSTRAP_ATTEMPTS:
            time.sleep(1)
    raise LaunchAgentError(f"launchctl bootstrap failed: {result.stderr.strip()}")


def uninstall(paths, launchctl=_launchctl):
    """Remove the schedule and the code copy. Settings and queued scans stay."""
    result = launchctl("bootout", f"{_domain()}/{LABEL}")
    if result.returncode != 0 and is_loaded(launchctl):
        raise LaunchAgentError(f"launchctl bootout failed: {result.stderr.strip()}")

    paths.plist.unlink(missing_ok=True)
    shutil.rmtree(paths.app, ignore_errors=True)
