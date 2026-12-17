"""Command line interface of the on-device collector"""

import argparse
import getpass
import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from agent import launchagent, library_reader
from agent.collector import read_state, run_once
from agent.config import ConfigError, load_config, make_config, save_config
from agent.files import Paths, private_dir
from agent.outbox import Outbox


logger = logging.getLogger(__name__)

LOG_BYTES = 1_000_000
LOG_BACKUPS = 3


def _parser():
    parser = argparse.ArgumentParser(
        prog="python3 -m agent",
        description="Upload snapshots of the Apple Music library to your server",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("device-id", help="Show this device's ID")

    configure = commands.add_parser("configure", help="Set the server URL and token")
    configure.add_argument("--server", help="Server URL, such as https://host:8080")

    run = commands.add_parser("run", help="Scan and upload once")
    run.add_argument(
        "--scheduled",
        action="store_true",
        help="Log to the log file only (used by the LaunchAgent)",
    )

    commands.add_parser("status", help="Show configuration, queue and last run")

    install = commands.add_parser("install", help="Run on a schedule")
    install.add_argument(
        "--every",
        type=int,
        default=launchagent.DEFAULT_INTERVAL_MINUTES,
        metavar="MINUTES",
        help="Interval in minutes (default: %(default)s)",
    )
    install.add_argument(
        "--python",
        # The interpreter behind a virtual environment, which may be temporary
        default=getattr(sys, "_base_executable", None) or sys.executable,
        help="Python 3.10+ for the LaunchAgent (default: %(default)s)",
    )

    commands.add_parser("uninstall", help="Stop running on a schedule")
    return parser


def _configure_logging(paths, scheduled):
    private_dir(paths.logs)
    handlers = [
        RotatingFileHandler(
            paths.logs / "agent.log", maxBytes=LOG_BYTES, backupCount=LOG_BACKUPS
        )
    ]
    if not scheduled:
        handlers.append(logging.StreamHandler())

    package = logging.getLogger("agent")
    package.setLevel(logging.INFO)
    for old in list(package.handlers):
        package.removeHandler(old)
        old.close()
    for handler in handlers:
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        package.addHandler(handler)


def configure_command(args, paths):
    try:
        current = load_config(paths.config)
    except ConfigError:
        current = None

    server = args.server
    if not server:
        hint = f" [{current.server_url}]" if current else ""
        server = input(f"Server URL{hint}: ") or (current and current.server_url) or ""

    # Never taken as an argument, which other processes and shell history can see
    hint = " (blank keeps the current one)" if current else ""
    if sys.stdin.isatty():
        token = getpass.getpass(f"Token{hint}: ")
    else:
        token = sys.stdin.readline()
    token = token.strip() or (current and current.token) or ""

    config = make_config(server, token)
    save_config(paths.config, config)
    print(f"Saved to {paths.config}")
    if config.server_url.startswith("http://"):
        print("Warning: over http:// the token and library are sent unencrypted")
    return 0


def run_command(args, paths):
    _configure_logging(paths, args.scheduled)
    try:
        return 0 if run_once(load_config(paths.config), paths) else 1
    except ConfigError as e:
        logger.error(str(e))
    except Exception:
        logger.exception("Unexpected error")
    return 1


def status_command(args, paths):
    print(f"Device ID:      {library_reader.get_device_id(paths.device_id)}")
    try:
        config = load_config(paths.config)
        print(f"Server:         {config.server_url}")
        print("Token:          set")
    except ConfigError as e:
        print(f"Server:         {e}")

    outbox = Outbox(paths.outbox, paths.rejected)
    print(f"Queued scans:   {len(outbox.pending())}")
    print(f"Rejected scans: {len(outbox.rejected())} (in {paths.rejected})")

    if not paths.plist.exists():
        schedule = "not installed"
    elif launchagent.is_loaded():
        schedule = "installed and loaded"
    else:
        schedule = "installed but not loaded"
    print(f"LaunchAgent:    {schedule}")

    state = read_state(paths)
    if state:
        print(f"Last run:       {state.get('last_run')}")
        print(f"  Scan:         {state.get('scan')} - {state.get('scan_message')}")
        upload = state.get("upload_message")
        print(
            f"  Upload:       {state.get('upload')}"
            + (f" - {upload}" if upload else "")
        )
        print(f"Last upload:    {state.get('last_upload') or 'never'}")
    else:
        print("Last run:       never")
    print(f"Log:            {paths.logs / 'agent.log'}")
    return 0


def device_id_command(args, paths):
    print(library_reader.get_device_id(paths.device_id))
    return 0


def install_command(args, paths):
    load_config(paths.config)
    launchagent.install(paths, args.python, args.every)
    print(f"Installed, running every {args.every} minutes using {args.python}")
    print(
        "It has started a first run. With Music open, allow the request to control "
        "Music if macOS asks, then check: python3 -m agent status"
    )
    return 0


def uninstall_command(args, paths):
    launchagent.uninstall(paths)
    print(f"Uninstalled. Settings and queued scans are still in {paths.root}")
    return 0


COMMANDS = {
    "device-id": device_id_command,
    "configure": configure_command,
    "run": run_command,
    "status": status_command,
    "install": install_command,
    "uninstall": uninstall_command,
}


def main(argv=None, paths=None):
    args = _parser().parse_args(argv)
    paths = paths or Paths(Path.home())
    try:
        return COMMANDS[args.command](args, paths)
    except (
        ConfigError,
        launchagent.LaunchAgentError,
        library_reader.LibraryReadError,
        OSError,
    ) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("Cancelled", file=sys.stderr)
        return 1
