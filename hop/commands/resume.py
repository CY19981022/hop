"""`hop resume --to <agent|auto>` - pack + launch the target CLI in the same worktree. OWNER: module F.

Library functions here (``choose_target``, ``prepare_handoff``, ``launch``) are reused by
``hop watch``. Every external effect is injectable: ``which`` (PATH lookup) and ``runner``
(process start), so tests never start a real agent CLI.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from hop.adapters import adapter_names, get_adapter
from hop.commands._common import (
    EXIT_ERROR,
    EXIT_OK,
    AgentProjectMismatch,
    add_source_arguments,
    agent_project_directory,
    err,
    load_source_session,
    project_mismatch_error,
    same_project,
)
from hop.launch import (
    MODES,
    Runner,
    Which,
    build_argv,
    default_runner,
    format_command,
    is_installed,
    resolve_argv,
)
from hop.limits import DEFAULT_COOLDOWN, LimitState
from hop.model import HandoffPack, LimitEvent, Session, from_dict
from hop.pack import build_pack, write_pack

HELP = "pack the current session and launch another agent on the same worktree"

DEFAULT_PREFERENCE: tuple[str, ...] = ("claude", "codex", "gemini", "opencode")
PREFER_ENV = "HOP_PREFER"


def add_arguments(p: argparse.ArgumentParser) -> None:
    add_source_arguments(p)
    p.add_argument(
        "--to",
        dest="target",
        required=True,
        choices=[*adapter_names(), "auto"],
        help="agent to hand off to; `auto` = first installed, non-limited agent in --prefer order",
    )
    add_target_arguments(p)
    p.add_argument(
        "--pack",
        type=Path,
        help="reuse an existing pack (.md or .json written by `hop pack`) instead of building one",
    )
    p.add_argument(
        "--dry-run", action="store_true", help="write the pack and print the command; do not launch"
    )
    add_pack_arguments(p)
    p.add_argument(
        "agent_args",
        nargs=argparse.REMAINDER,
        help="extra arguments for the target CLI, after `--` (e.g. -- --model X)",
    )


def add_pack_arguments(p: argparse.ArgumentParser) -> None:
    """Pack-builder flags (module E's ``build_pack`` options), same spelling as `hop pack`."""
    from hop.pack.builder import DEFAULT_MAX_TOKENS

    p.add_argument(
        "--rerun-tests",
        nargs="?",
        const="auto",
        default=None,
        metavar="CMD",
        help="re-run the test suite now and record the fresh result in the pack (executes "
        "project code!); CMD overrides the auto-detected command",
    )
    p.add_argument(
        "--rerun-timeout",
        type=float,
        default=300.0,
        metavar="SEC",
        help="timeout for --rerun-tests",
    )
    p.add_argument(
        "--max-tokens",
        type=int,
        default=DEFAULT_MAX_TOKENS,
        metavar="N",
        help=f"approximate size budget of the markdown pack in tokens; 0 = unlimited "
        f"(default {DEFAULT_MAX_TOKENS})",
    )


def pack_options(args: argparse.Namespace) -> dict:
    """``build_pack`` keyword arguments from the pack flags (defaults if absent)."""
    rerun = getattr(args, "rerun_tests", None)
    opts: dict = {"rerun_tests": False if rerun is None else (True if rerun == "auto" else rerun)}
    if getattr(args, "rerun_timeout", None) is not None:
        opts["rerun_timeout"] = args.rerun_timeout
    if hasattr(args, "max_tokens"):
        opts["max_tokens"] = args.max_tokens
    return opts


def add_target_arguments(p: argparse.ArgumentParser) -> None:
    """Flags shared by resume and watch for target selection / launch."""
    p.add_argument(
        "--prefer",
        help=f"comma-separated preference order for auto (default: ${PREFER_ENV} or "
        f"{','.join(DEFAULT_PREFERENCE)})",
    )
    p.add_argument(
        "--mode",
        choices=MODES,
        default="interactive",
        help="interactive TUI (default) or non-interactive one-shot (claude -p, codex exec, ...)",
    )


# --------------------------------------------------------------------------- library


def preference(spec: str | None = None) -> list[str]:
    raw = spec or os.environ.get(PREFER_ENV) or ",".join(DEFAULT_PREFERENCE)
    known = set(adapter_names())
    out: list[str] = []
    for a in (x.strip().lower() for x in raw.split(",")):
        if a in known and a not in out:
            out.append(a)
    return out or list(DEFAULT_PREFERENCE)


@dataclass
class Choice:
    target: str | None
    reasons: list[str] = field(default_factory=list)  # why candidates were skipped / warnings


def choose_target(
    requested: str,
    *,
    source: str | None,
    state: LimitState,
    prefer: Sequence[str] | None = None,
    which: Which = shutil.which,
    now: datetime | None = None,
    exclude: Sequence[str] = (),
) -> Choice:
    """Pick the target agent. ``requested`` is an agent name or ``"auto"``.

    auto = first agent in ``prefer`` that is not the source, not excluded, installed, and not
    limited (per ``state``). An explicit agent is always honoured but produces warnings.
    """
    reasons: list[str] = []
    if requested != "auto":
        if requested == source:
            reasons.append(f"warning: target {requested} is also the source agent")
        until = state.limited_until(requested, now=now)
        if until:
            reasons.append(f"warning: {requested} is marked limited until {until.isoformat()}")
        return Choice(requested, reasons)
    for a in prefer or preference():
        if a == source:
            reasons.append(f"skip {a}: source agent")
        elif a in exclude:
            reasons.append(f"skip {a}: excluded")
        elif not is_installed(a, which):
            reasons.append(f"skip {a}: not on PATH")
        elif (until := state.limited_until(a, now=now)) is not None:
            reasons.append(f"skip {a}: limited until {until.isoformat()}")
        else:
            return Choice(a, reasons)
    return Choice(None, reasons)


def load_pack_file(path: Path) -> tuple[Path, HandoffPack]:
    """Return (markdown path to hand to the agent, parsed pack) for an existing pack."""
    path = Path(path).expanduser().absolute()
    js = path if path.suffix == ".json" else path.with_suffix(".json")
    md = path if path.suffix == ".md" else path.with_suffix(".md")
    pack = from_dict(HandoffPack, json.loads(js.read_text(encoding="utf-8")))
    return (md if md.exists() else js), pack


def prepare_handoff(
    cwd: Path,
    session: Session | None,
    target: str | None,
    *,
    pack_opts: dict | None = None,
) -> tuple[Path, HandoffPack]:
    """Build + write a pack (module E entry points only); return (markdown path, pack).

    ``pack_opts`` is passed to ``build_pack`` (``rerun_tests``, ``rerun_timeout``, ``max_tokens``).
    """
    pack = build_pack(cwd, session, target=target, **(pack_opts or {}))
    md, _js = write_pack(pack, Path(cwd) / ".hop")
    return md, pack


def record_source_limit(
    state: LimitState,
    ev: LimitEvent | None,
    *,
    now: datetime | None = None,
    cooldown: timedelta = DEFAULT_COOLDOWN,
) -> None:
    if ev is not None and ev.agent:
        state.mark_limited(ev, now=now, cooldown=cooldown)


def launch(
    argv: Sequence[str],
    cwd: Path,
    *,
    which: Which = shutil.which,
    runner: Runner = default_runner,
) -> int:
    resolved = resolve_argv(argv, which)
    if resolved is None:
        err(f"{argv[0]!r} not found on PATH - install it first (see `hop doctor`)")
        return EXIT_ERROR
    return runner(resolved, Path(cwd))


def _extra(args: argparse.Namespace) -> list[str]:
    extra = list(getattr(args, "agent_args", None) or [])
    if extra and extra[0] == "--":
        extra = extra[1:]
    return extra


# --------------------------------------------------------------------------- command


def run(
    args: argparse.Namespace,
    *,
    which: Which | None = None,
    runner: Runner | None = None,
) -> int:
    which = which or shutil.which
    runner = runner or default_runner
    cwd = Path(args.cwd).resolve()
    state = LimitState.for_cwd(cwd)

    session: Session | None = None
    existing: tuple[Path, HandoffPack] | None = None
    if args.pack:
        try:
            existing = load_pack_file(args.pack)
        except (OSError, ValueError, TypeError) as e:
            err(f"cannot read pack {args.pack}: {e}")
            return EXIT_ERROR
        source = existing[1].source_agent
        limit_ev = existing[1].limit_event
        pack_cwd = existing[1].cwd
        if not same_project(pack_cwd, cwd):
            msg = project_mismatch_error(f"handoff pack {args.pack}", pack_cwd, cwd)
            if not getattr(args, "force", False):
                err(msg)
                return EXIT_ERROR
            print(
                f"hop: warning: handoff pack {args.pack} belongs to {pack_cwd}, but the current "
                f"project is {cwd}; using it here because of --force",
                file=sys.stderr,
            )
    else:
        session, rc = load_source_session(args)
        if rc is not None:
            return rc
        source = session.agent if session else args.source
        limit_ev = session.limit_events[-1] if session and session.limit_events else None

    record_source_limit(state, limit_ev)
    choice = choose_target(
        args.target, source=source, state=state, prefer=preference(args.prefer), which=which
    )
    for r in choice.reasons:
        print(r, file=sys.stderr)
    if choice.target is None:
        err("no agent available for --to auto (all skipped, see above); pick one with --to")
        if limit_ev:
            state.save()
        return EXIT_ERROR
    target = choice.target
    extra = _extra(args)
    try:
        agent_project_directory(target, extra, cwd, force=args.force)
    except AgentProjectMismatch as e:
        err(str(e))
        return EXIT_ERROR

    if existing:
        md = existing[0]
        if getattr(args, "rerun_tests", None) is not None:
            print("hop: --rerun-tests is ignored with --pack (reusing it as-is)", file=sys.stderr)
    else:
        md, _pack = prepare_handoff(cwd, session, target, pack_opts=pack_options(args))
    argv = build_argv(target, md, cwd, mode=args.mode, extra_args=extra)
    print(f"pack: {md}")
    print(f"target: {target}")
    print("launch: " + format_command(argv))
    if limit_ev:
        state.save()
    if args.dry_run:
        return EXIT_OK
    if resolve_argv(argv, which) is None:
        display = get_adapter(target).display_name
        err(f"{argv[0]!r} not found on PATH - install {display} first (see `hop doctor`)")
        return EXIT_ERROR
    state.record_relay(source, target)
    state.save()
    return launch(argv, cwd, which=which, runner=runner)
