"""Build and run the argv that starts a target agent with a pack. OWNER: module F (resume/watch).

Every supported CLI accepts an *initial prompt*; Hop does not stuff the whole pack into argv
(size limits, shell quoting, process listings). It passes a short bootstrap prompt that tells
the agent to read the pack file first.

Flags below were verified against `--help` of: claude-code 2.1.337, codex-cli 0.174.0,
gemini-cli 0.72.1, opencode 1.19.6 (see docs/dev-env.md). Re-verify when bumping versions.

    agent     interactive (default)            non-interactive (``mode="exec"``)
    claude    claude "<prompt>"                claude -p "<prompt>"
    codex     codex "<prompt>"                 codex exec "<prompt>"
    gemini    gemini -i "<prompt>"             gemini -p "<prompt>"
    opencode  opencode --prompt "<prompt>"     opencode run "<prompt>"

Hop never adds auth/login flags and never touches credentials: it starts the CLI exactly as the
user would, so only agents already logged in on this machine can actually do work.

Cross-platform notes:
* ``which()`` resolves ``PATHEXT`` on Windows (npm installs ``claude.cmd`` shims); we pass the
  *resolved* path to ``subprocess`` so CreateProcess finds ``.cmd``/``.exe`` without ``shell=True``.
* ``format_command`` quotes for display with POSIX rules (``shlex``) or Windows rules
  (``list2cmdline``); argv itself is never joined into a shell string.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Literal

Mode = Literal["interactive", "exec"]
MODES: tuple[str, ...] = ("interactive", "exec")

BOOTSTRAP = (
    "You are taking over a coding session that another AI agent had to stop (it ran out of "
    "usage, or the user handed it off). First read the Hop handoff pack at {pack} - it holds the verified repo state, the "
    "goal, decisions, failed attempts and next steps. Verify it with `git status` and `git diff`, "
    "then continue with the next steps. Do not ask the user to repeat context that is in the pack."
)

BINARIES: dict[str, str] = {
    "claude": "claude",
    "codex": "codex",
    "gemini": "gemini",
    "opencode": "opencode",
}

# agent -> mode -> argv prefix; the prompt is appended as the last argument
_FLAGS: dict[str, dict[str, list[str]]] = {
    "claude": {"interactive": [], "exec": ["-p"]},
    "codex": {"interactive": [], "exec": ["exec"]},
    "gemini": {"interactive": ["-i"], "exec": ["-p"]},
    "opencode": {"interactive": ["--prompt"], "exec": ["run"]},
}

Which = Callable[[str], "str | None"]
Runner = Callable[[Sequence[str], Path], int]


def bootstrap_prompt(pack_path: Path) -> str:
    return BOOTSTRAP.format(pack=pack_path)


def build_argv(
    agent: str,
    pack_path: Path,
    cwd: Path,
    *,
    mode: str = "interactive",
    extra_args: Sequence[str] = (),
) -> list[str]:
    """argv for ``agent``; the caller runs it with ``cwd=cwd``. Never executes anything.

    ``extra_args`` (e.g. ``["--model", "x"]``) go between the agent's flags and the prompt.
    """
    if agent not in _FLAGS:
        raise KeyError(f"no launcher for agent {agent!r}")
    if mode not in MODES:
        raise ValueError(f"unknown launch mode {mode!r}; expected one of {MODES}")
    return [BINARIES[agent], *_FLAGS[agent][mode], *extra_args, bootstrap_prompt(pack_path)]


def working_directory_override(agent: str | None, args: Sequence[str]) -> Path | None:
    """The last explicit workdir flag supported by the target CLI, if any."""
    flags = {
        "codex": ("-C", "--cd"),
        "opencode": ("--dir",),
    }.get(agent)
    if flags is None:
        return None
    directory = None
    remaining = iter(args)
    for arg in remaining:
        if arg == "--":
            break
        flag, separator, value = arg.partition("=")
        if flag in flags:
            raw = value if separator else next(remaining, "")
            if raw:
                directory = Path(raw)
        elif agent == "codex" and arg.startswith("-C") and len(arg) > 2:
            directory = Path(arg[2:])
    return directory


def is_installed(agent: str, which: Which = shutil.which) -> bool:
    return which(BINARIES.get(agent, agent)) is not None


def resolve_argv(argv: Sequence[str], which: Which = shutil.which) -> list[str] | None:
    """Replace argv[0] by its full path (PATHEXT-aware on Windows); None if not on PATH."""
    exe = which(argv[0])
    if exe is None:
        return None
    return [exe, *argv[1:]]


def format_command(argv: Sequence[str], platform: str | None = None) -> str:
    """Human-readable, copy-pasteable command line for the given platform's shell."""
    platform = platform or sys.platform
    if platform.startswith("win"):
        return subprocess.list2cmdline(list(argv))
    return shlex.join(argv)


def default_runner(argv: Sequence[str], cwd: Path) -> int:
    """Run ``argv`` in ``cwd`` attached to the current terminal; return its exit code."""
    try:
        return subprocess.call(list(argv), cwd=os.fspath(cwd))
    except KeyboardInterrupt:
        return 130
