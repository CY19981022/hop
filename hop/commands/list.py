"""`hop list` - list sessions across agents. OWNER: module A."""

from __future__ import annotations

import argparse
from pathlib import Path

from hop.adapters import adapter_names, all_adapters
from hop.commands._common import EXIT_OK

HELP = "list known agent sessions (newest first)"


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("--agent", choices=adapter_names(), help="only this agent")
    where = p.add_mutually_exclusive_group()
    where.add_argument(
        "--cwd",
        type=Path,
        default=Path.cwd(),
        help="only sessions started in this directory (default: .)",
    )
    where.add_argument(
        "--all",
        dest="all_dirs",
        action="store_true",
        help="list sessions from every directory (cannot be combined with --cwd)",
    )
    p.add_argument("--limit", type=int, default=10, help="max rows per agent")


def run(args: argparse.Namespace) -> int:
    cwd = None if args.all_dirs else args.cwd
    for ad in all_adapters():
        if args.agent and ad.name != args.agent:
            continue
        print(f"[{ad.name}] {ad.display_name}")
        try:
            refs = ad.list_sessions(cwd)
        except NotImplementedError:
            print("  (adapter not implemented yet)")
            continue
        if not refs:
            print("  (no sessions)")
        for r in refs[: args.limit]:
            print(f"  {r.session_id}  {r.updated_at or '-':<25}  {r.cwd or '-'}  {r.title or ''}")
    return EXIT_OK
