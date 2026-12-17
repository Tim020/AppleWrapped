#!/usr/bin/env python3
"""Administration: users, devices and reports."""

import argparse
import json
import sys
from datetime import date

from aw_server.logger import configure_logging
from aw_server.settings import Settings
from db import reports
from db.bootstrap import BootstrapError, bootstrap
from services.accounts import AccountError, Accounts


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description=__doc__)
    root.add_argument("--settings-path")
    commands = root.add_subparsers(dest="command", required=True)

    create = commands.add_parser("create-user", help="Create a user")
    create.add_argument("--timezone", required=True, help="e.g. Europe/London")

    register = commands.add_parser(
        "register-device", help="Register a device and print its token once"
    )
    register.add_argument("--user", required=True)
    register.add_argument("--device-id", required=True, help="From the device agent")
    register.add_argument("--name", required=True)
    library = register.add_mutually_exclusive_group()
    library.add_argument("--library", help="An existing library ID")
    library.add_argument(
        "--new-library",
        action="store_true",
        help="This device does not share the user's iCloud library",
    )
    register.add_argument(
        "--rotate", action="store_true", help="Replace the token of a known device"
    )

    revoke = commands.add_parser("revoke-device", help="Stop a device's token")
    revoke.add_argument("--user", required=True)
    revoke.add_argument("--device-id", required=True)

    report = commands.add_parser("report", help="Print a report as JSON")
    report.add_argument("--user", required=True)
    report.add_argument("--start-date", type=date.fromisoformat)
    report.add_argument("--end-date", type=date.fromisoformat)
    report.add_argument("--limit", type=int, default=10)

    stats = commands.add_parser("stats", help="Database statistics as JSON")
    stats.add_argument("--user", required=True)
    return root


def run(args, store):
    accounts = Accounts(store)
    if args.command == "create-user":
        print(accounts.create_user(args.timezone))
    elif args.command == "register-device":
        token = accounts.register_device(
            args.user,
            args.device_id,
            args.name,
            new_library=args.new_library,
            library_id=args.library,
            rotate=args.rotate,
        )
        print("Token (shown only once):", file=sys.stderr)
        print(token)
    elif args.command == "revoke-device":
        accounts.revoke_device(args.user, args.device_id)
        print("Revoked", file=sys.stderr)
    elif args.command == "report":
        user = accounts.get_user(args.user)
        start, end = reports.utc_range(user["timezone"], args.start_date, args.end_date)
        result = reports.wrapped(store, args.user, start, end, args.limit)
        print(json.dumps(result, indent=2))
    else:
        accounts.get_user(args.user)
        print(json.dumps(reports.database_stats(store, args.user), indent=2))


def main(argv=None):
    args = parser().parse_args(argv)
    settings = Settings(args.settings_path)
    configure_logging("WARNING")
    try:
        store = bootstrap(settings)
    except BootstrapError as error:
        sys.exit(str(error))
    try:
        run(args, store)
    except AccountError as error:
        sys.exit(str(error))
    finally:
        store.close()


if __name__ == "__main__":
    main()
