"""Shared CLI helpers. OWNER: module A."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from hop.adapters import adapter_names, get_adapter
from hop.model import Session

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_NOT_IMPLEMENTED = 2


def err(msg: str) -> None:
    print(f"hop: {msg}", file=sys.stderr)


def add_source_arguments(p: argparse.ArgumentParser) -> None:
    """--cwd / --from / --session / --no-session: shared by pack and resume."""
    p.add_argument(
        "--cwd", type=Path, default=Path.cwd(), help="repo/worktree to pack (default: .)"
    )
    p.add_argument(
        "--from", dest="source", choices=adapter_names(), help="agent to read the session from"
    )
    p.add_argument(
        "--session", dest="session_id", help="session id (default: newest session for --cwd)"
    )
    p.add_argument(
        "--no-session",
        action="store_true",
        help="pack repo state only (git status/diff/commits); do not read any agent session",
    )


def load_source_session(args: argparse.Namespace) -> tuple[Session | None, int | None]:
    """Resolve and load the source session. Returns (session, None) or (None, exit_code)."""
    if args.no_session:
        return None, None
    if not args.source:
        err(
            "choose --from <agent> (claude|codex|gemini|opencode), or pass --no-session for repo-only"
        )
        return None, EXIT_ERROR
    ad = get_adapter(args.source)
    try:
        sid = args.session_id
        if not sid:
            refs = ad.list_sessions(args.cwd)
            if not refs:
                err(f"no {ad.display_name} sessions found for {args.cwd}")
                return None, EXIT_ERROR
            sid = refs[0].session_id
        return ad.load(sid), None
    except NotImplementedError as e:
        err(f"{e}. The {ad.display_name} adapter is not implemented yet; use --no-session for now.")
        return None, EXIT_NOT_IMPLEMENTED
    except LookupError as e:
        err(str(e))
        return None, EXIT_ERROR
