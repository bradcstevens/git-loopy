#!/usr/bin/env python3
"""Shared liveness checks for ledger claims and their recovery locks."""

import argparse
from chain_ledger import claim_is_stale, owner_is_gone, recovery_guard


def main() -> None:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)

    owner_gone = commands.add_parser("owner-gone")
    owner_gone.add_argument("pid", type=int)
    owner_gone.add_argument("start")

    stale = commands.add_parser("claim-stale")
    stale.add_argument("claim_dir")
    stale.add_argument("stale_after_seconds", type=int)

    for command in ("recovery-acquire", "recovery-release"):
        recovery = commands.add_parser(command)
        recovery.add_argument("directory")
        recovery.add_argument("pid", type=int)
        recovery.add_argument("start")
        recovery.add_argument("stale_after_seconds", type=int)

    arguments = parser.parse_args()
    if arguments.command == "owner-gone":
        result = owner_is_gone(arguments.pid, arguments.start)
    elif arguments.command == "claim-stale":
        if arguments.stale_after_seconds < 0:
            parser.error("stale_after_seconds must be non-negative")
        result = claim_is_stale(arguments.claim_dir, arguments.stale_after_seconds)
    else:
        if arguments.stale_after_seconds < 0:
            parser.error("stale_after_seconds must be non-negative")
        result = recovery_guard(
            arguments.command, arguments.directory, arguments.pid,
            arguments.start, arguments.stale_after_seconds,
        )
    print("true" if result else "false")


if __name__ == "__main__":
    main()
