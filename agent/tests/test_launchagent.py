"""Tests of the LaunchAgent commands, with launchctl replaced by a fake"""

import plistlib
import subprocess
from unittest.mock import patch

import pytest

from agent import cli, launchagent
from agent.files import LABEL, Paths


class FakeLaunchctl:
    def __init__(self, failing=()):
        self.failing = failing
        self.calls = []

    def __call__(self, *args):
        self.calls.append(args)
        code = 1 if args[0] in self.failing else 0
        return subprocess.CompletedProcess(args, code, "", "made-up error")


@pytest.fixture
def paths(tmp_path):
    return Paths(tmp_path)


def test_install(paths):
    launchctl = FakeLaunchctl()

    launchagent.install(paths, "/made-up/python3", launchctl=launchctl)

    plist = plistlib.loads(paths.plist.read_bytes())
    assert plist["Label"] == LABEL
    assert plist["ProgramArguments"] == [
        "/made-up/python3",
        "-m",
        "agent",
        "run",
        "--scheduled",
    ]
    assert plist["WorkingDirectory"] == str(paths.app)
    assert plist["StartCalendarInterval"] == [{"Minute": 0}]
    assert plist["RunAtLoad"] is True
    assert (paths.app / "agent" / "__main__.py").exists()
    assert not (paths.app / "agent" / "tests").exists()
    assert paths.logs.is_dir()
    assert [c[0] for c in launchctl.calls] == ["bootout", "enable", "bootstrap"]


def test_reinstall(paths):
    for _ in range(2):
        launchagent.install(paths, "/made-up/python3", launchctl=FakeLaunchctl())


def test_install_reports_bootstrap_failure(paths):
    with patch.object(launchagent.time, "sleep"):
        with pytest.raises(launchagent.LaunchAgentError, match="made-up error"):
            launchagent.install(
                paths, "/made-up/python3", launchctl=FakeLaunchctl(["bootstrap"])
            )


def test_uninstall_keeps_data(paths):
    launchagent.install(paths, "/made-up/python3", launchctl=FakeLaunchctl())
    paths.config.write_text("kept")

    # Not being loaded is fine
    launchagent.uninstall(paths, FakeLaunchctl(["bootout", "print"]))

    assert not paths.plist.exists()
    assert not paths.app.exists()
    assert paths.config.exists()


def test_uninstall_fails_if_still_loaded(paths):
    with pytest.raises(launchagent.LaunchAgentError):
        launchagent.uninstall(paths, FakeLaunchctl(["bootout"]))


@pytest.mark.parametrize(
    ("minutes", "expected"),
    [
        (15, [{"Minute": m} for m in (0, 15, 30, 45)]),
        (60, [{"Minute": 0}]),
        (360, [{"Hour": h, "Minute": 0} for h in (0, 6, 12, 18)]),
        (1440, [{"Hour": 0, "Minute": 0}]),
    ],
)
def test_intervals(minutes, expected):
    assert launchagent.calendar_intervals(minutes) == expected


@pytest.mark.parametrize("minutes", [0, -5, 7, 90, 300, 2880])
def test_unsupported_intervals(minutes):
    with pytest.raises(launchagent.LaunchAgentError):
        launchagent.calendar_intervals(minutes)


def test_install_command_needs_configuration(paths):
    with patch.object(launchagent, "install") as install:
        assert cli.main(["install"], paths) == 1

    install.assert_not_called()
