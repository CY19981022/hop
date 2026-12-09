"""The Hop MCP tools. OWNER: module G.

Each tool wraps *public* functions of other modules only (CONTRIBUTING.md, "Interface hand-offs"):
``hop.pack.build_pack/write_pack/render_markdown``, ``hop.adapters.get_adapter`` and
``Adapter.list_sessions/load``, ``hop.limits.detect_limit``.

Security stance for tools (they can be driven by prompt-injected text):
* ``hop_pack`` always redacts - there is no ``--no-redact`` equivalent;
* ``hop_read_pack`` only reads ``pack-*.md|json`` files that live in a ``.hop`` directory;
* nothing here launches another agent or executes anything.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import hop.pack as hop_pack
from hop.adapters import adapter_names, get_adapter
from hop.commands._common import same_project
from hop.launch import format_command
from hop.limits import detect_limit
from hop.model import AGENT_NAMES, LimitEvent, Session

MAX_READ_CHARS = 200_000
DEFAULT_READ_CHARS = 60_000
PACK_NAME_RE = re.compile(r"^pack-[A-Za-z0-9._-]+\.(md|json)$")


class ToolError(Exception):
    """Raised for bad arguments / unusable inputs; becomes an ``isError`` tool result."""


@dataclass
class ToolResult:
    text: str
    data: dict[str, Any] = field(default_factory=dict)
    is_error: bool = False

    def to_mcp(self) -> dict[str, Any]:
        out: dict[str, Any] = {"content": [{"type": "text", "text": self.text}]}
        if self.data:
            out["structuredContent"] = self.data
        if self.is_error:
            out["isError"] = True
        return out


@dataclass
class Tool:
    name: str
    title: str
    description: str
    properties: dict[str, dict[str, Any]]
    required: list[str]
    handler: Callable[[dict[str, Any]], ToolResult]
    read_only: bool = True

    @property
    def input_schema(self) -> dict[str, Any]:
        schema: dict[str, Any] = {
            "type": "object",
            "properties": self.properties,
            "additionalProperties": False,
        }
        if self.required:
            schema["required"] = list(self.required)
        return schema

    def descriptor(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "inputSchema": self.input_schema,
            "annotations": {
                "readOnlyHint": self.read_only,
                "destructiveHint": False,
                "idempotentHint": self.read_only,
                "openWorldHint": False,
            },
        }


# --------------------------------------------------------------------------- argument checking

_TYPES: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "boolean": (bool,),
    "integer": (int,),
    "number": (int, float),
}


def validate_arguments(tool: Tool, args: dict[str, Any]) -> None:
    """Small JSON-Schema subset check (type / enum / required / unknown keys / bounds)."""
    for key in tool.required:
        if key not in args:
            raise ToolError(f"missing required argument: {key}")
    for key, value in args.items():
        spec = tool.properties.get(key)
        if spec is None:
            raise ToolError(f"unknown argument: {key} (allowed: {', '.join(tool.properties)})")
        typ = spec.get("type")
        if typ in _TYPES and (
            not isinstance(value, _TYPES[typ])
            or (typ in ("integer", "number") and isinstance(value, bool))
        ):
            raise ToolError(f"argument {key} must be a {typ}")
        if "enum" in spec and value not in spec["enum"]:
            raise ToolError(f"argument {key} must be one of: {', '.join(spec['enum'])}")
        if typ in ("integer", "number") and isinstance(value, (int, float)):
            if "minimum" in spec and value < spec["minimum"]:
                raise ToolError(f"argument {key} must be >= {spec['minimum']}")
            if "maximum" in spec and value > spec["maximum"]:
                raise ToolError(f"argument {key} must be <= {spec['maximum']}")


def call_tool(name: str, args: dict[str, Any]) -> ToolResult:
    """Run a tool; never raises - failures come back as ``is_error`` results."""
    tool = TOOLS.get(name)
    if tool is None:
        return ToolResult(f"unknown tool: {name}", is_error=True)
    try:
        validate_arguments(tool, args)
        return tool.handler(args)
    except ToolError as e:
        return ToolResult(str(e), is_error=True)
    except NotImplementedError as e:
        return ToolResult(f"not implemented yet: {e}", is_error=True)
    except LookupError as e:  # SessionNotFound, unknown agent
        return ToolResult(str(e), is_error=True)
    except OSError as e:
        return ToolResult(f"I/O error: {e}", is_error=True)
    except Exception as e:
        return ToolResult(f"{type(e).__name__}: {e}", is_error=True)


# --------------------------------------------------------------------------- shared helpers


def _cwd(args: dict[str, Any]) -> Path:
    raw = args.get("cwd")
    path = Path(raw).expanduser() if raw else Path.cwd()
    path = path.resolve()
    if not path.is_dir():
        raise ToolError(f"cwd is not a directory: {path}")
    return path


def _adapter(name: str):
    if name not in adapter_names():
        raise ToolError(f"unknown agent {name!r}; known: {', '.join(adapter_names())}")
    return get_adapter(name)


def _load_session(agent: str, session_id: str | None, cwd: Path) -> Session:
    """Newest session of ``agent`` for ``cwd`` (or ``session_id``)."""
    ad = _adapter(agent)
    sid = session_id
    if not sid:
        refs = ad.list_sessions(cwd)
        if not refs:
            raise ToolError(f"no {ad.display_name} sessions found for {cwd}")
        sid = refs[0].session_id
    return ad.load(sid)


def _parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:  # contract: RFC 3339; naive values are taken as UTC
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)  # normalise any offset (+08:00, ...) to UTC


# --------------------------------------------------------------------------- hop_pack


def _tool_pack(args: dict[str, Any]) -> ToolResult:
    cwd = _cwd(args)
    source = args.get("from_agent")
    session = _load_session(source, args.get("session_id"), cwd) if source else None
    if session is None and args.get("session_id"):
        raise ToolError("session_id needs from_agent")
    warnings: list[str] = []
    if session is not None and not same_project(session.cwd, cwd):
        message = (
            f"{source} session {session.session_id} belongs to {session.cwd}, but cwd is {cwd}."
        )
        if not args.get("force", False):
            raise ToolError(f"{message} Set cwd to the session's project, or set force=true.")
        warnings.append(f"{message} Continuing because force=true.")
    pack = hop_pack.build_pack(cwd, session, target=args.get("target"), redact=True)
    md, js = hop_pack.write_pack(pack, cwd / ".hop")
    git = pack.git
    lines = [
        f"Wrote handoff pack: {md}",
        f"JSON copy: {js}",
        f"source: {pack.source_agent or 'repo only (no session)'}"
        f" -> target: {pack.target_agent or 'unspecified'}",
        f"repo: branch {git.branch or '-'}, {len(git.status)} changed file(s)"
        if git.is_repo
        else "repo: not a git repository",
    ]
    if pack.facts.goal:
        lines.append(f"goal: {pack.facts.goal[:300]}")
    lines.append(
        f"redacted {pack.redactions.count} secret(s) {pack.redactions.kinds or ''}".strip()
    )
    warnings.extend(pack.warnings)
    lines.extend(f"warning: {w}" for w in warnings[:5])
    if args.get("include_markdown"):
        lines += ["", hop_pack.render_markdown(pack)]
    argv = [
        "hop",
        "resume",
        "--pack",
        str(js),
        "--to",
        str(args.get("target") or "AGENT"),
        "--cwd",
        str(cwd),
    ]
    lines.append(f"Next: hop_read_pack to read it, or `{format_command(argv)}` to continue.")
    data = {
        "markdown_path": str(md),
        "json_path": str(js),
        "source_agent": pack.source_agent,
        "target_agent": pack.target_agent,
        "session_id": pack.session_id,
        "redactions": {"count": pack.redactions.count, "kinds": dict(pack.redactions.kinds)},
        "warnings": warnings,
    }
    return ToolResult("\n".join(lines), data)


# --------------------------------------------------------------------------- hop_list_sessions


def _tool_list_sessions(args: dict[str, Any]) -> ToolResult:
    cwd = Path(args["cwd"]).expanduser().resolve() if args.get("cwd") else None
    limit = args.get("limit", 10)
    names = [args["agent"]] if args.get("agent") else adapter_names()
    groups: list[dict[str, Any]] = []
    lines: list[str] = []
    for name in names:
        ad = _adapter(name)
        group: dict[str, Any] = {"agent": name, "sessions": []}
        lines.append(f"[{name}] {ad.display_name}")
        try:
            refs = ad.list_sessions(cwd)
        except NotImplementedError:
            group["note"] = "adapter not implemented yet"
            lines.append("  (adapter not implemented yet)")
        except Exception as e:  # one broken store must not hide the others
            group["note"] = f"error: {type(e).__name__}: {e}"
            lines.append(f"  (error: {type(e).__name__}: {e})")
        else:
            if not refs:
                lines.append("  (no sessions)")
            for r in refs[:limit]:
                group["sessions"].append(
                    {
                        "session_id": r.session_id,
                        "cwd": r.cwd,
                        "updated_at": r.updated_at,
                        "title": r.title,
                    }
                )
                lines.append(
                    f"  {r.session_id}  {r.updated_at or '-'}  {r.cwd or '-'}  {r.title or ''}"
                )
        groups.append(group)
    return ToolResult("\n".join(lines), {"agents": groups})


# --------------------------------------------------------------------------- hop_read_pack


def _find_pack(cwd: Path, fmt: str) -> Path:
    hop_dir = cwd / ".hop"
    candidates = [p for p in hop_dir.glob(f"pack-*.{fmt}") if p.is_file()]
    if not candidates:
        raise ToolError(f"no pack-*.{fmt} in {hop_dir}; call hop_pack first")
    return max(candidates, key=lambda p: (p.stat().st_mtime_ns, p.name))


def _tool_read_pack(args: dict[str, Any]) -> ToolResult:
    cwd = _cwd(args)
    fmt = args.get("format", "md")
    if args.get("path"):
        raw = Path(args["path"]).expanduser()
        path = (raw if raw.is_absolute() else cwd / raw).resolve()
        if path.parent.name != ".hop" or not PACK_NAME_RE.match(path.name):
            raise ToolError("path must be a pack-*.md|json file inside a .hop directory")
        if not path.is_file():
            raise ToolError(f"no such pack: {path}")
    else:
        path = _find_pack(cwd, fmt)
    max_chars = args.get("max_chars", DEFAULT_READ_CHARS)
    text = path.read_text(encoding="utf-8", errors="replace")
    truncated = len(text) > max_chars
    if truncated:
        text = text[:max_chars] + f"\n\n[... truncated at {max_chars} characters; pack is longer]"
    return ToolResult(
        text, {"path": str(path), "truncated": truncated, "format": path.suffix.lstrip(".")}
    )


# --------------------------------------------------------------------------- hop_status


def _event_dict(ev: LimitEvent) -> dict[str, Any]:
    return {
        "message": ev.message,
        "window": ev.window,
        "resets_at": ev.resets_at,
        "timestamp": ev.timestamp,
    }


def _assistant_recovery_times(session: Session) -> list[datetime]:
    """Times of normal assistant messages (docs/formats.md: "Recovery = next normal assistant line")."""
    out = []
    for m in session.messages:
        if m.role == "assistant" and m.kind == "message" and m.text.strip():
            t = _parse_ts(m.timestamp)
            if t is not None:
                out.append(t)
    return out


def _limit_still_active(session: Session, ev: LimitEvent) -> bool:
    """A limit counts as cleared once the agent produced a normal assistant message after it."""
    at = _parse_ts(ev.timestamp)
    if at is None:
        return True
    return not any(t > at for t in _assistant_recovery_times(session))


DEFAULT_WARN_PERCENT = 80.0


def _session_usage(session: Session) -> float | None:
    """Newest usage reading of the session (``Session.usage_percent``, clamped to [0, 100] by the model; re-clamped here defensively)."""
    pct = getattr(session, "usage_percent", None)
    if isinstance(pct, bool) or not isinstance(pct, (int, float)) or pct < 0:
        return None
    return float(min(pct, 100.0))


def _newest_event_time(events: list[LimitEvent]) -> datetime | None:
    times = [t for t in (_parse_ts(e.timestamp) for e in events) if t is not None]
    return max(times) if times else None


@dataclass
class _Timeline:
    """What the session log says about limits and recovery, decided by time where possible."""

    active_hit: LimitEvent | None  # newest limit event that is still in force
    recovered: bool  # there was a limit hit, but a later recovery evidence cleared it
    reading_superseded: bool  # the usage reading is older than the newest limit event


def _analyse(session: Session, pct: float | None) -> _Timeline:
    """Combine limit events, assistant-message recovery and the usage reading.

    Recovery evidence = a normal assistant message, or a usage reading below 100 % taken later.
    All timestamps are compared as aware UTC (``_parse_ts`` treats naive ones as UTC).
    """
    events = list(session.limit_events)
    usage_at = _parse_ts(getattr(session, "usage_at", None))
    reading_low = pct is not None and pct < 100 and usage_at is not None
    assistants = _assistant_recovery_times(session)

    newest_at = _newest_event_time(events)
    superseded = bool(newest_at is not None and usage_at is not None and usage_at < newest_at)

    active: list[LimitEvent] = []
    cleared = False
    for ev in events:
        at = _parse_ts(ev.timestamp)
        if at is None:
            active.append(ev)  # cannot tell whether it was cleared: treat as in force
            continue
        recovered_after = any(t > at for t in assistants) or (reading_low and usage_at > at)
        if recovered_after:
            cleared = True
        else:
            active.append(ev)
    # newest active event: by time when known, otherwise the last one in list order
    hit = None
    if active:
        dated = [(t, i) for i, e in enumerate(active) if (t := _parse_ts(e.timestamp)) is not None]
        hit = active[max(dated)[1]] if dated else active[-1]
    return _Timeline(hit, cleared and not active, superseded)


def _tool_status(args: dict[str, Any]) -> ToolResult:
    """States: limit_reached > near_limit > ok / unknown.

    * limit_reached: a limit hit that is still in force (``Session.limit_events`` not cleared by a
      later normal assistant message or a later reading below 100 %, or limit wording in
      ``recent_text``), or a usage reading of 100 % that is not older than the newest recovery
      evidence / limit event (or there is no limit event at all).
    * near_limit: no active hit, and the newest usage reading (``Session.usage_percent``) is in
      ``[warn_percent, 100)``.
    * ``LimitEvent`` only represents hits, so it is never used as a usage reading.
    * Without ``Session.usage_at`` the reading cannot be placed in time: fall back to the
      message-based recovery logic and treat a reading of 100 % as current only if no limit event
      was recorded.
    """
    agent = args["agent"]
    cwd = _cwd(args)
    _adapter(agent)
    warn = float(args.get("warn_percent", DEFAULT_WARN_PERCENT))
    data: dict[str, Any] = {
        "agent": agent,
        "state": "unknown",
        "limit_event": None,
        "used_percent": None,
        "usage_window": None,
        "usage_at": None,
        "warn_percent": warn,
    }
    notes: list[str] = []

    # 1) real limit hit reported by the caller?
    event: LimitEvent | None = None
    if args.get("recent_text"):
        event = detect_limit(agent, args["recent_text"])
        if event:
            notes.append("limit wording found in the supplied recent_text")
    session: Session | None = None
    if event is None:
        try:
            session = _load_session(agent, args.get("session_id"), cwd)
        except NotImplementedError:
            notes.append(f"{agent} adapter not implemented yet; cannot read its session")
        except (ToolError, LookupError) as e:
            notes.append(str(e))
    elif session is None:  # recent_text matched: still load the session for the usage reading
        try:
            session = _load_session(agent, args.get("session_id"), cwd)
        except (NotImplementedError, ToolError, LookupError, OSError):
            session = None

    pct = _session_usage(session) if session is not None else None
    usage_at_raw = getattr(session, "usage_at", None) if session is not None else None
    timeline: _Timeline | None = None
    if session is not None:
        data["session_id"] = session.session_id
        timeline = _analyse(session, pct)

    if event is None and timeline is not None and session is not None:
        if timeline.active_hit is not None:
            event = timeline.active_hit
        else:
            # structured signals missing: fall back to wording of the last error/limit messages
            # (not when a recorded limit event was cleared by later recovery evidence)
            for m in [] if timeline.recovered else reversed(session.messages[-5:]):
                if m.kind in ("limit", "error") and (found := detect_limit(agent, m.text)):
                    event = found
                    break
            data["state"] = "ok"
            if timeline.recovered:
                notes.append("a past limit was recorded but the agent has recovered since")
    if event is not None:
        data["state"] = "limit_reached"
        data["limit_event"] = _event_dict(event)

    # 2) usage reading from the Session (never from LimitEvent)
    if pct is not None and session is not None:
        data["used_percent"] = pct
        data["usage_window"] = session.usage_window
        data["usage_at"] = usage_at_raw if isinstance(usage_at_raw, str) else None
        if data["state"] == "ok" and timeline is not None:
            usage_at = _parse_ts(usage_at_raw if isinstance(usage_at_raw, str) else None)
            if pct >= 100:
                if timeline.reading_superseded:
                    notes.append("the 100% usage reading is older than the newest limit event")
                elif _reading_after_recovery(session, usage_at):
                    data["state"] = "limit_reached"
                else:
                    notes.append("usage reached 100% but the agent has recovered since")
            elif warn <= pct and not timeline.reading_superseded:
                data["state"] = "near_limit"
            elif warn <= pct:
                notes.append("the usage reading is older than the newest limit event")
    elif session is not None:
        notes.append(
            "no usage percentage in the session log; cannot warn about an approaching limit"
        )
    data["notes"] = notes

    window = data["usage_window"]
    if data["state"] == "limit_reached":
        reset = event.resets_at if event else None
        head = f"{agent}: usage limit reached" + (f" (resets {reset})" if reset else "")
        tail = "Hand off now: call hop_pack with target=<other agent>."
    elif data["state"] == "near_limit":
        head = (
            f"{agent}: near its usage limit - {pct:g}% used"
            f"{' of the ' + window + ' window' if window else ''}"
            f" (warning threshold {warn:g}%)"
        )
        tail = "Consider preparing a handoff: call hop_pack with target=<other agent>."
    elif data["state"] == "ok":
        head = f"{agent}: no active usage-limit signal in the newest session"
        tail = (
            f"Usage {pct:g}% is below the warning threshold {warn:g}%."
            if pct is not None
            else "Hop cannot predict an approaching limit without usage percentages in the session log."
        )
    else:
        head = f"{agent}: status unknown"
        tail = "Pass recent_text (terminal output) to check wording, or use hop_pack anyway."
    lines = [head, *(f"note: {n}" for n in notes), tail]
    return ToolResult("\n".join(lines), data)


def _reading_after_recovery(session: Session, usage_at: datetime | None) -> bool:
    """Is a >=100 % reading current, i.e. not preceded-then-recovered?

    No limit event at all -> yes. With ``usage_at``: yes unless a recovery evidence (normal
    assistant message after a limit event) is strictly later. Without ``usage_at``: the old
    approximation - yes only if the session recorded no limit event.
    """
    if not session.limit_events:
        return True
    if usage_at is None:
        return False
    recovery = _recovery_evidence_times(session)
    return not any(t > usage_at for t in recovery)


def _recovery_evidence_times(session: Session) -> list[datetime]:
    """Assistant-message times that come after some dated limit event."""
    hits = [t for t in (_parse_ts(e.timestamp) for e in session.limit_events) if t is not None]
    if not hits:
        return []
    first = min(hits)
    return [t for t in _assistant_recovery_times(session) if t > first]


# --------------------------------------------------------------------------- registry

_AGENT_ENUM = list(AGENT_NAMES)
_CWD = {
    "type": "string",
    "description": "Repo / worktree directory (default: the server's working directory).",
}

TOOLS: dict[str, Tool] = {
    t.name: t
    for t in [
        Tool(
            name="hop_pack",
            title="Build a handoff pack",
            description=(
                "Build a secret-redacted handoff pack (markdown + JSON) from the repo state and, "
                "optionally, an agent session, and write it to <cwd>/.hop/pack-*.md. Use when the "
                "user wants to continue in another agent or this agent is out of quota. Omit "
                "from_agent for a repo-only pack."
            ),
            properties={
                "cwd": _CWD,
                "from_agent": {
                    "type": "string",
                    "enum": _AGENT_ENUM,
                    "description": "Agent whose session to read (normally the calling agent).",
                },
                "session_id": {
                    "type": "string",
                    "description": "Session id (default: newest session for cwd). Needs from_agent.",
                },
                "target": {
                    "type": "string",
                    "enum": _AGENT_ENUM,
                    "description": "Agent that will receive the pack.",
                },
                "force": {
                    "type": "boolean",
                    "description": "Allow a session from another project (default false).",
                },
                "include_markdown": {
                    "type": "boolean",
                    "description": "Also return the rendered markdown inline (default false).",
                },
            },
            required=[],
            handler=_tool_pack,
            read_only=False,
        ),
        Tool(
            name="hop_list_sessions",
            title="List agent sessions",
            description=(
                "List known coding-agent sessions (newest first) per agent, optionally for one "
                "agent or one directory. Agents whose adapter is not implemented are reported "
                "as such."
            ),
            properties={
                "agent": {"type": "string", "enum": _AGENT_ENUM, "description": "Only this agent."},
                "cwd": {
                    "type": "string",
                    "description": "Only sessions started in this directory.",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 100,
                    "description": "Max sessions per agent (default 10).",
                },
            },
            required=[],
            handler=_tool_list_sessions,
        ),
        Tool(
            name="hop_read_pack",
            title="Read a handoff pack",
            description=(
                "Read a handoff pack written by hop_pack (default: the newest pack in "
                "<cwd>/.hop). Only pack-*.md / pack-*.json files inside a .hop directory can be read."
            ),
            properties={
                "cwd": _CWD,
                "path": {
                    "type": "string",
                    "description": "Specific pack file (absolute, or relative to cwd).",
                },
                "format": {
                    "type": "string",
                    "enum": ["md", "json"],
                    "description": "Which newest pack to read when path is omitted (default md).",
                },
                "max_chars": {
                    "type": "integer",
                    "minimum": 1000,
                    "maximum": MAX_READ_CHARS,
                    "description": f"Truncate output (default {DEFAULT_READ_CHARS}).",
                },
            },
            required=[],
            handler=_tool_read_pack,
        ),
        Tool(
            name="hop_status",
            title="Usage-limit status of an agent",
            description=(
                "Has this agent hit its usage/rate limit, or is it close? Reads the newest session "
                "of the agent for cwd and reports limit_reached / near_limit / ok / unknown (with "
                "reset time when known). near_limit means the newest recorded usage "
                "(Session.usage_percent, 0-100) is at or above warn_percent (default 80). Optionally pass "
                "recent_text (terminal output) to match limit wording directly. The result "
                "includes used_percent, usage_window and usage_at (time of the reading). A reading "
                "taken after a recorded limit and below 100% counts as recovered; a reading older "
                "than the newest limit event is ignored."
            ),
            properties={
                "agent": {
                    "type": "string",
                    "enum": _AGENT_ENUM,
                    "description": "Agent to check (normally the calling agent).",
                },
                "cwd": _CWD,
                "session_id": {"type": "string", "description": "Session id (default: newest)."},
                "recent_text": {
                    "type": "string",
                    "description": "Recent terminal / error output to scan for limit wording.",
                },
                "warn_percent": {
                    "type": "number",
                    "minimum": 0,
                    "maximum": 100,
                    "description": "Usage percentage at which to report near_limit (default 80).",
                },
            },
            required=["agent"],
            handler=_tool_status,
        ),
    ]
}

__all__ = ["TOOLS", "Tool", "ToolError", "ToolResult", "call_tool", "validate_arguments"]
