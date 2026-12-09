"""Install the skill / slash-command files into an agent's user config dir. OWNER: module G.

``hop install-integrations --agent claude|codex|gemini|opencode|all``

* **Dry-run by default**: prints every file it would write; ``--apply`` really writes.
* Existing files that differ are backed up first (``<name>.hop-bak-<timestamp>``).
* Files shared with the user (``AGENTS.md``, ``GEMINI.md`` of the user) are never replaced: Hop
  maintains one marked block (``<!-- hop:begin -->`` ... ``<!-- hop:end -->``) inside them.
* Only the agent's own user config dir is touched (``~/.claude``, ``~/.codex``, ``~/.gemini``,
  ``~/.config/opencode``, honouring ``CLAUDE_CONFIG_DIR`` / ``CODEX_HOME`` / ``XDG_CONFIG_HOME``).
  ``--home`` redirects everything (tests and sandboxes). Agent settings files (``settings.json``,
  ``config.toml``, ``opencode.json``) are never edited - register the MCP server with the printed command.

The payload lives in ``hop/mcp/data`` (a byte-identical mirror of the repo's ``skills/`` tree,
enforced by ``tests/test_skills_files.py``) so it also works from a pip-installed wheel.
"""

from __future__ import annotations

import argparse
import os
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

HELP = "install Hop skill / slash-command files for an agent (dry-run unless --apply)"

DATA_DIR = Path(__file__).parent / "data"
AGENTS = ("claude", "codex", "gemini", "opencode")
BLOCK_BEGIN = (
    "<!-- hop:begin (managed by `hop install-integrations`; edits inside are overwritten) -->"
)
BLOCK_END = "<!-- hop:end -->"

# agent -> how to register the MCP server (we never edit the agent's settings files ourselves)
MCP_HINTS: dict[str, str] = {
    "claude": "claude mcp add --scope user hop -- hop mcp",
    "codex": "codex mcp add hop -- hop mcp",
    "gemini": "(nothing to do: the installed extension registers the `hop` MCP server; restart gemini)",
    "opencode": (
        "add to ~/.config/opencode/opencode.json:  "
        '"mcp": {"hop": {"type": "local", "command": ["hop", "mcp"], "enabled": true}}'
    ),
}


class InstallError(Exception):
    """Unusable destination (symlink, broken marker block ...)."""


@dataclass
class Action:
    agent: str
    dest: Path
    content: str
    kind: str  # "file" | "block"
    status: str = "create"  # create | update | unchanged
    backup: Path | None = None

    @property
    def will_write(self) -> bool:
        return self.status != "unchanged"


# --------------------------------------------------------------------------- planning


def _dirs(agent: str, home: Path, env: Mapping[str, str], *, home_forced: bool) -> Path:
    """Agent config dir. With an explicit ``--home`` env overrides are ignored on purpose."""

    def pick(var: str, default: Path) -> Path:
        value = None if home_forced else env.get(var)
        return Path(value).expanduser() if value else default

    if agent == "claude":
        return pick("CLAUDE_CONFIG_DIR", home / ".claude")
    if agent == "codex":
        return pick("CODEX_HOME", home / ".codex")
    if agent == "gemini":
        return home / ".gemini"
    if agent == "opencode":
        xdg = pick("XDG_CONFIG_HOME", home / ".config")
        return xdg / "opencode"
    raise InstallError(f"unknown agent {agent!r}; known: {', '.join(AGENTS)}")


def _src(rel: str) -> str:
    return (DATA_DIR / rel).read_text(encoding="utf-8")


def _layout(agent: str, base: Path) -> list[tuple[Path, str, str]]:
    """(destination, kind, source-relative-path) for one agent."""
    if agent == "claude":
        return [
            (base / "skills/hop/SKILL.md", "file", "hop/SKILL.md"),
            (base / "commands/handoff.md", "file", "claude/commands/handoff.md"),
        ]
    if agent == "codex":
        return [
            (base / "skills/hop/SKILL.md", "file", "hop/SKILL.md"),
            (base / "prompts/handoff.md", "file", "codex/prompts/handoff.md"),
            (base / "AGENTS.md", "block", "codex/AGENTS.snippet.md"),
        ]
    if agent == "gemini":
        ext = base / "extensions/hop"
        return [
            (ext / "gemini-extension.json", "file", "gemini/gemini-extension.json"),
            (ext / "GEMINI.md", "file", "gemini/GEMINI.md"),
            (ext / "commands/handoff.toml", "file", "gemini/commands/handoff.toml"),
        ]
    if agent == "opencode":
        return [
            (base / "skill/hop/SKILL.md", "file", "hop/SKILL.md"),
            # legacy singular dir: understood by old and new OpenCode releases
            (base / "command/handoff.md", "file", "opencode/command/handoff.md"),
            (base / "AGENTS.md", "block", "opencode/AGENTS.snippet.md"),
        ]
    raise InstallError(f"unknown agent {agent!r}; known: {', '.join(AGENTS)}")


def render_block(snippet: str) -> str:
    return f"{BLOCK_BEGIN}\n{snippet.strip()}\n{BLOCK_END}\n"


def merge_block(existing: str, snippet: str) -> str:
    """Insert or replace the managed block inside ``existing``."""
    block = render_block(snippet)
    b, e = existing.find(BLOCK_BEGIN), existing.find(BLOCK_END)
    if b == -1 and e == -1:
        if not existing.strip():
            return block
        return existing.rstrip("\n") + "\n\n" + block
    if b == -1 or e == -1 or e < b:
        raise InstallError("found a damaged hop:begin/hop:end block; fix or remove it by hand")
    end = e + len(BLOCK_END)
    if existing[end : end + 1] == "\n":
        end += 1
    return existing[:b] + block + existing[end:]


def plan(
    agent: str, home: Path, env: Mapping[str, str] | None = None, *, home_forced: bool = False
) -> list[Action]:
    """Work out what installing ``agent``'s integration would do (no writes)."""
    env = os.environ if env is None else env
    base = _dirs(agent, home, env, home_forced=home_forced)
    actions: list[Action] = []
    for dest, kind, rel in _layout(agent, base):
        if dest.is_symlink():
            raise InstallError(f"refusing to write through a symlink: {dest}")
        snippet = _src(rel)
        old = dest.read_text(encoding="utf-8") if dest.is_file() else None
        if dest.exists() and not dest.is_file():
            raise InstallError(f"destination exists and is not a file: {dest}")
        new = merge_block(old or "", snippet) if kind == "block" else snippet
        if old is None:
            status = "create"
        elif old == new:
            status = "unchanged"
        else:
            status = "update"
        actions.append(Action(agent, dest, new, kind, status))
    return actions


# --------------------------------------------------------------------------- applying


def _backup_path(dest: Path) -> Path:
    stamp = time.strftime("%Y%m%d%H%M%S")
    cand = dest.with_name(f"{dest.name}.hop-bak-{stamp}")
    n = 1
    while cand.exists():
        n += 1
        cand = dest.with_name(f"{dest.name}.hop-bak-{stamp}-{n}")
    return cand


def apply(actions: list[Action]) -> None:
    """Write every action; existing differing files are copied to a backup first."""
    for a in actions:
        if not a.will_write:
            continue
        a.dest.parent.mkdir(parents=True, exist_ok=True)
        if a.status == "update":
            a.backup = _backup_path(a.dest)
            a.backup.write_bytes(a.dest.read_bytes())
        a.dest.write_text(a.content, encoding="utf-8")


# --------------------------------------------------------------------------- CLI


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--agent",
        required=True,
        choices=[*AGENTS, "all"],
        help="agent to install for ('all' = the four supported agents)",
    )
    p.add_argument(
        "--apply",
        action="store_true",
        help="really write the files (default: dry-run, only show what would be written)",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="show the plan only (this is the default; kept for explicitness)",
    )
    p.add_argument(
        "--home",
        type=Path,
        help="treat this directory as $HOME (also ignores CLAUDE_CONFIG_DIR/CODEX_HOME/XDG_*)",
    )


def run(args: argparse.Namespace) -> int:
    import sys

    if args.apply and args.dry_run:
        print("hop: --apply and --dry-run are mutually exclusive", file=sys.stderr)
        return 1
    home_forced = args.home is not None
    home = (
        Path(args.home).expanduser() if home_forced else Path(os.environ.get("HOME") or Path.home())
    )
    agents = list(AGENTS) if args.agent == "all" else [args.agent]
    try:
        plans = [(a, plan(a, home, home_forced=home_forced)) for a in agents]
        if args.apply:
            for _, actions in plans:
                apply(actions)
    except (InstallError, OSError) as e:
        print(f"hop: {e}", file=sys.stderr)
        return 1
    verbs = {"create": "created", "update": "updated", "unchanged": "unchanged"}
    for agent, actions in plans:
        print(f"[{agent}]")
        for a in actions:
            what = "merge block into" if a.kind == "block" and a.status != "unchanged" else ""
            if args.apply:
                line = f"  {verbs[a.status]:<9} {a.dest}"
                if a.backup:
                    line += f"   (backup: {a.backup})"
            else:
                verb = {
                    "create": "would create",
                    "update": "would update",
                    "unchanged": "unchanged",
                }
                line = f"  {verb[a.status]:<12} {a.dest}"
                if a.status == "update":
                    line += "   (existing file would be backed up first)"
            if what:
                line += f"   [{what} marked hop block]"
            print(line)
        print(f"  MCP: {MCP_HINTS[agent]}")
    if not args.apply:
        print("\ndry-run: nothing written. Re-run with --apply to install.")
    return 0
