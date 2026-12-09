"""`hop` console entry point. OWNER: module A (core).

Thin dispatcher: every subcommand lives in ``hop/commands/<name>.py`` and owns its own flags.
"""

from __future__ import annotations

import argparse
import importlib
import sys
from collections.abc import Sequence
from pathlib import Path

import hop
from hop.commands import COMMANDS
from hop.commands._common import EXIT_ERROR, err


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hop",
        description="Hand off a coding-agent session to another agent with a verified state pack.",
        epilog="Example: claude hit its limit?  hop resume --from claude --to codex",
    )
    parser.add_argument("--version", action="version", version=f"hop {hop.__version__}")
    sub = parser.add_subparsers(dest="command", metavar="<command>")
    for name in COMMANDS:
        mod = importlib.import_module(f"hop.commands.{name.replace('-', '_')}")
        sp = sub.add_parser(name, help=mod.HELP, description=mod.HELP)
        mod.add_arguments(sp)
        sp.set_defaults(_run=mod.run, _command=name)
    return parser


def _cwd_must_exist(args: argparse.Namespace) -> bool:
    """True when --cwd is used as a working directory or as the default output location.

    ``list --cwd`` is only a filter on the directory recorded in sessions, and ``pack --cwd``
    with ``--out``/``--stdout`` may name a session's recorded project path that does not
    exist on this machine; those keep working.
    """
    name = getattr(args, "_command", None)
    if name in ("resume", "watch"):
        return True
    if name == "pack":
        return not (getattr(args, "out", None) or getattr(args, "stdout", False))
    return False


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "_run", None):
        parser.print_help()
        return 0
    cwd = getattr(args, "cwd", None)
    if cwd is not None and _cwd_must_exist(args) and not Path(cwd).is_dir():
        # Never create the directory or write <cwd>/.hop for a mistyped --cwd.
        err(f"--cwd {cwd}: not a directory")
        return EXIT_ERROR
    try:
        return int(args._run(args))
    except NotImplementedError as e:
        print(f"hop: not implemented yet: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
