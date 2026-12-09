"""Shared CLI helpers. OWNER: module A."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

from hop.adapters import adapter_names, get_adapter
from hop.launch import working_directory_override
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
        "--force",
        action="store_true",
        help="use a session or pack even when it belongs to a different project than --cwd",
    )
    p.add_argument(
        "--no-session",
        action="store_true",
        help="pack repo state only (git status/diff/commits); do not read any agent session",
    )


def _project_root(path: Path) -> Path:
    """Top level of the git work tree containing ``path``; ``path`` itself outside a repo."""
    path = Path(path).expanduser().resolve()
    try:
        p = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=path,
            capture_output=True,
            text=True,
            timeout=10,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
        )
    except (OSError, subprocess.TimeoutExpired):
        return path
    return Path(p.stdout.strip()).resolve() if p.returncode == 0 and p.stdout.strip() else path


def same_project(a: str | Path | None, b: str | Path) -> bool:
    """True when ``a`` and ``b`` are the same project (same git top level, or same directory).

    ``a`` unknown (``None``/empty) counts as a match: nothing to compare. A missing directory
    is compared by its resolved path only.
    """
    if not a:
        return True
    pa, pb = Path(a).expanduser(), Path(b).expanduser()
    ra = _project_root(pa) if pa.is_dir() else pa.resolve()
    rb = _project_root(pb) if pb.is_dir() else pb.resolve()
    return ra == rb


def project_mismatch_error(what: str, other: str | None, cwd: Path) -> str:
    return (
        f"{what} belongs to {other}, but the current project is {Path(cwd).resolve()}. "
        "Run hop from that project (or pass --cwd), or add --force to use it here anyway."
    )


class AgentProjectMismatch(ValueError):
    """An agent command declares a project other than Hop's working project."""


def agent_project_directory(agent: str | None, argv: list[str], cwd: Path, *, force: bool) -> Path:
    """Resolve a supported agent directory override and check it against Hop's project."""
    declared = working_directory_override(agent, argv)
    if declared is None:
        return cwd
    directory = (cwd / declared.expanduser()).resolve()
    if not same_project(directory, cwd):
        what = f"{agent} command"
        if not force:
            raise AgentProjectMismatch(project_mismatch_error(what, str(directory), cwd))
        print(
            f"hop: warning: {what} selects {directory} instead of {cwd}; "
            "continuing because of --force",
            file=sys.stderr,
        )
    return directory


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
        session = ad.load(sid)
    except NotImplementedError as e:
        err(f"{e}. The {ad.display_name} adapter is not implemented yet; use --no-session for now.")
        return None, EXIT_NOT_IMPLEMENTED
    except LookupError as e:
        err(str(e))
        return None, EXIT_ERROR
    if not same_project(session.cwd, args.cwd):
        if not getattr(args, "force", False):
            err(project_mismatch_error(f"{ad.display_name} session {sid}", session.cwd, args.cwd))
            return None, EXIT_ERROR
        print(
            f"hop: warning: {ad.display_name} session {sid} belongs to {session.cwd}, but the "
            f"current project is {Path(args.cwd).resolve()}; using it here because of --force",
            file=sys.stderr,
        )
    return session, None
