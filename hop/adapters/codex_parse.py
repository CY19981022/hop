"""Codex CLI rollout parser (rollout JSONL -> ``Session``). OWNER: module C.

Defensive by design (docs/formats.md): corrupt lines, truncated last line, unknown record or
payload types and odd field shapes never raise - they are summarised in ``Session.warnings``.
Format reference: docs/formats.md#codex-cli.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from hop.adapters.codex_tools import (
    command_text,
    decode_output,
    is_test_command,
    output_tail,
    parse_changes,
    parse_patch,
    rel_path,
    shell_reads,
    summarize_test_output,
    truncate_result,
)
from hop.model import (
    FileTouch,
    LimitEvent,
    Message,
    Session,
    TestRun,
    ToolCall,
    clamp_percent,
)

AGENT = "codex"
MAX_LINE_WARNINGS = 20

# envelope / payload types we understand but deliberately do not turn into messages
_IGNORED_EVENTS = {
    "task_started",
    "task_complete",
    "turn_started",
    "turn_complete",
    "turn_aborted",
    "token_count",
    "context_compacted",
    "item_completed",
    "item_started",
    "agent_reasoning",
    "agent_reasoning_raw_content",
    "agent_reasoning_section_break",
    "thread_settings_applied",
    "exec_command_begin",
    "exec_command_output_delta",
    "patch_apply_begin",
    "web_search_begin",
    "web_search_end",
    "mcp_tool_call_begin",
    "mcp_tool_call_end",
    "sub_agent_activity",
    "thread_rolled_back",
    "undo_started",
    "undo_completed",
    "background_event",
    "stream_error",
    "view_image_tool_call",
    "plan_update",
    "entered_review_mode",
    "exited_review_mode",
    "shutdown_complete",
    "session_configured",
    "warning",
}
_IGNORED_RESPONSE_ITEMS = {
    "web_search_call",
    "ghost_snapshot",
    "agent_message",
    "inter_agent_communication_metadata",
    "compaction",
    "other",
}
_CALL_TYPES = {"function_call", "custom_tool_call", "local_shell_call"}
_OUTPUT_TYPES = {"function_call_output", "custom_tool_call_output", "local_shell_call_output"}
_RESPONSE_TYPES = {
    "message",
    "reasoning",
    *_CALL_TYPES,
    *_OUTPUT_TYPES,
    *_IGNORED_RESPONSE_ITEMS,
}

# ------------------------------------------------------------------ injected prompt filtering

_AGENTS_BLOCK = re.compile(
    r"# AGENTS\.md instructions for [^\n]*\n(?:\s*<INSTRUCTIONS>.*?(?:</INSTRUCTIONS>|\Z))?",
    re.S,
)
_TAG_BLOCK = re.compile(
    r"<(environment_context|user_instructions|instructions|permissions instructions|"
    r"collaboration_mode|turn_aborted|user_action|skill|subagent_notification|"
    r"recent_conversation|apps_instructions|skills_instructions)>.*?</\1>",
    re.S | re.I,
)


def strip_injected(text: str) -> str:
    """Remove Codex-injected context (AGENTS.md, environment_context, user_instructions, ...).

    Returns the genuine user text; empty string if the whole message was injected context.
    """
    text = _AGENTS_BLOCK.sub("", text)
    text = _TAG_BLOCK.sub("", text)
    return text.strip()


# ------------------------------------------------------------------ small helpers


def parse_ts(value: Any) -> datetime | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def iso_z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _ts_str(value: Any) -> str | None:
    """Pass RFC 3339 strings through; convert epoch numbers; drop anything else."""
    if isinstance(value, str):
        return value if parse_ts(value) else None
    dt = parse_ts(value)
    return iso_z(dt) if dt else None


def mtime_iso(path: Path) -> str | None:
    """File modification time as RFC 3339 UTC - the fallback when no record timestamp exists."""
    try:
        return iso_z(datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc))
    except OSError:
        return None


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for part in content:
        if isinstance(part, dict) and isinstance(part.get("text"), str):
            parts.append(part["text"])
        elif isinstance(part, str):
            parts.append(part)
    return "\n".join(parts)


def window_label(minutes: Any, fallback: str | None = None) -> str | None:
    if isinstance(minutes, (int, float)) and not isinstance(minutes, bool):
        if 240 <= minutes <= 360:
            return "five_hour"
        if 9000 <= minutes <= 11000:
            return "seven_day"
        if 1380 <= minutes <= 1500:
            return "daily"
        return f"{int(minutes)}m"
    return fallback


def rate_windows(rate_limits: Any, ts: datetime | None) -> list[dict[str, Any]]:
    """Normalise ``token_count.rate_limits`` -> [{slot, window, used_percent, resets_at}]."""
    out: list[dict[str, Any]] = []
    if not isinstance(rate_limits, dict):
        return out
    for slot in ("primary", "secondary"):
        d = rate_limits.get(slot)
        if not isinstance(d, dict):
            continue
        if "used_percent" not in d:
            continue
        used = clamp_percent(d.get("used_percent"))  # [0,100]; negative/NaN/inf/non-numeric -> None
        resets: datetime | None = None
        if isinstance(d.get("resets_at"), (int, float)):
            resets = parse_ts(d["resets_at"])
        elif isinstance(d.get("resets_in_seconds"), (int, float)) and ts:
            resets = ts + timedelta(seconds=float(d["resets_in_seconds"]))
        out.append(
            {
                "slot": slot,
                "window": window_label(d.get("window_minutes"), slot),
                "used_percent": used,
                "resets_at": resets,
            }
        )
    return out


_TRY_AGAIN = re.compile(r"try again at (.+?)\.?\s*$", re.I)
_TEXT_FORMATS = (
    "%b %d, %Y %I:%M %p",
    "%B %d, %Y %I:%M %p",
    "%b %d, %Y %H:%M",
    "%Y-%m-%d %H:%M",
    "%I:%M %p",
    "%I %p",
    "%H:%M",
)


def parse_reset_text(message: str, now: datetime | None) -> datetime | None:
    """Leniently parse ``... try again at <time>.``; naive times are taken as *local* time."""
    m = _TRY_AGAIN.search(message.strip())
    if not m:
        return None
    raw = re.sub(r"(\d+)(?:st|nd|rd|th)\b", r"\1", m.group(1).strip()).replace("\u202f", " ")
    for fmt in _TEXT_FORMATS:
        try:
            dt = datetime.strptime(raw, fmt)
        except ValueError:
            continue
        if "%Y" not in fmt:  # time-of-day only: next occurrence after the event
            base = (now or datetime.now(timezone.utc)).astimezone()
            dt = base.replace(hour=dt.hour, minute=dt.minute, second=0, microsecond=0)
            if dt < base:
                dt += timedelta(days=1)
            return dt
        return dt.astimezone()  # naive -> assume local timezone
    return None


# ------------------------------------------------------------------ the parser


class _State:
    def __init__(self, session: Session) -> None:
        self.s = session
        self.entries: list[tuple[str, Message]] = []  # (stream, message)
        self.calls: dict[str, ToolCall] = {}
        self.call_order: list[ToolCall] = []
        self.ended: dict[str, tuple[int | None, str]] = {}
        self.patch_changes: dict[str, list[tuple[str, str]]] = {}
        self.unknown: Counter[str] = Counter()
        self.line_warnings = 0
        self.metas = 0
        self.last_rl: tuple[datetime | None, list[dict[str, Any]]] = (None, [])
        self.last_rl_at: str | None = None  # RFC 3339 timestamp of that snapshot record
        self.limit_keys: list[tuple[str | None, str | None]] = []
        self.assumed_tz_warned = False
        self.had_record = False

    def warn(self, text: str) -> None:
        self.s.warnings.append(text)

    def line_warn(self, text: str) -> None:
        self.line_warnings += 1
        if self.line_warnings <= MAX_LINE_WARNINGS:
            self.warn(text)


def parse_rollout(path: Path, session_id: str) -> Session:
    """Parse one rollout file. Never raises on content problems."""
    session = Session(agent=AGENT, session_id=session_id, source_path=str(path))
    st = _State(session)
    try:
        raw = path.read_bytes().decode("utf-8", errors="replace")
    except OSError as e:
        st.warn(f"cannot read {path.name}: {e}")
        return session
    lines = raw.split("\n")
    seen: set[bytes] = set()
    dupes = 0
    last_nonempty = max((i for i, ln in enumerate(lines) if ln.strip()), default=-1)
    for idx, line in enumerate(lines):
        if not line.strip():
            continue
        lineno = idx + 1
        try:
            rec = json.loads(line)
        except ValueError:
            kind = (
                "truncated last line"
                if idx == last_nonempty and not raw.endswith("\n")
                else "invalid JSON"
            )
            st.line_warn(f"line {lineno}: {kind}, skipped")
            continue
        if not isinstance(rec, dict):
            st.line_warn(f"line {lineno}: not a JSON object, skipped")
            continue
        digest = hashlib.blake2b(line.encode("utf-8", "replace"), digest_size=12).digest()
        if st.metas > 1 and rec.get("type") in ("response_item", "event_msg") and digest in seen:
            dupes += 1  # history replayed by a resume/fork
            continue
        seen.add(digest)
        st.had_record = True
        try:
            _handle_record(st, rec)
        except Exception as e:
            st.line_warn(f"line {lineno}: unexpected record shape ({type(e).__name__}), skipped")
    if dupes:
        st.warn(f"skipped {dupes} duplicated record(s) replayed by a resume/fork")
    if session.updated_at is None:  # empty file / no record with a timestamp -> file mtime
        session.updated_at = mtime_iso(path)
        if not st.had_record:
            st.warn("no valid record found (empty or unreadable rollout); updated_at = file mtime")
    _finalize(st)
    return session


def _normalise(rec: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Envelope ``(type, payload)``; also accepts the legacy flat (pre-envelope) layout."""
    typ = rec.get("type")
    payload = rec.get("payload")
    if isinstance(payload, dict) and isinstance(typ, str):
        return typ, payload
    if typ is None and "id" in rec and "timestamp" in rec:  # legacy first line = session meta
        return "session_meta", rec
    if typ in _RESPONSE_TYPES:  # legacy flat response item
        return "response_item", rec
    if rec.get("record_type") == "state":
        return "state", rec
    return str(typ), rec


def _handle_record(st: _State, rec: dict[str, Any]) -> None:
    etype, payload = _normalise(rec)
    ts = _ts_str(rec.get("timestamp"))
    s = st.s
    if ts:
        s.updated_at = ts
        if s.started_at is None:
            s.started_at = ts
    if etype == "session_meta":
        _on_meta(st, payload, ts)
    elif etype == "turn_context":
        if isinstance(payload.get("model"), str) and payload["model"]:
            s.model = payload["model"]
        if s.cwd is None and isinstance(payload.get("cwd"), str):
            s.cwd = payload["cwd"]
    elif etype == "response_item":
        _on_response_item(st, payload, ts)
    elif etype == "event_msg":
        _on_event(st, payload, ts, rec.get("timestamp"))
    elif etype == "compacted":
        text = payload.get("message")
        if isinstance(text, str) and text.strip():
            st.entries.append(("other", Message("system", text.strip(), "summary", ts)))
    elif etype in ("state",):
        return
    else:
        st.unknown[f"{etype}"] += 1


def _on_meta(st: _State, p: dict[str, Any], ts: str | None) -> None:
    s = st.s
    st.metas += 1
    meta_cwd = p.get("cwd") if isinstance(p.get("cwd"), str) else None
    git = p.get("git") if isinstance(p.get("git"), dict) else {}
    if st.metas == 1:
        s.cwd = meta_cwd or s.cwd
        started = _ts_str(p.get("timestamp"))
        if started:
            s.started_at = started
    else:
        extra = f"id={p.get('id')}" if p.get("id") else "no id"
        note = f"resumed/continued segment #{st.metas} ({extra})"
        if meta_cwd and s.cwd and meta_cwd != s.cwd:
            note += f"; cwd changed {s.cwd} -> {meta_cwd} (kept first cwd)"
        st.warn(note)
    if isinstance(p.get("forked_from_id"), str):
        st.warn(f"forked from session {p['forked_from_id']}")
    if isinstance(git.get("branch"), str) and git["branch"]:
        s.git_branch = git["branch"]  # latest segment wins (current state)
    if isinstance(p.get("cli_version"), str):
        s.agent_version = p["cli_version"]
    if isinstance(p.get("model"), str) and p["model"] and not s.model:
        s.model = p["model"]


def _on_response_item(st: _State, p: dict[str, Any], ts: str | None) -> None:
    kind = p.get("type")
    if kind == "message":
        role = p.get("role")
        text = _content_text(p.get("content"))
        if role == "assistant" and text.strip():
            msg = Message("assistant", text.strip(), "message", ts, id=_str(p.get("id")))
            st.entries.append(("asst_resp", msg))
        elif role == "user":
            clean = strip_injected(text)
            if clean:
                st.entries.append(("user_resp", Message("user", clean, "message", ts)))
        # developer / system: injected instructions, never conversation
    elif kind == "reasoning":
        summary = p.get("summary")
        text = (
            "\n".join(
                x["text"] for x in summary if isinstance(x, dict) and isinstance(x.get("text"), str)
            )
            if isinstance(summary, list)
            else ""
        )
        if text.strip():
            st.entries.append(("other", Message("assistant", text.strip(), "thinking", ts)))
    elif kind in _CALL_TYPES:
        _on_call(st, p, ts)
    elif kind in _OUTPUT_TYPES:
        _on_output(st, p)
    elif kind in _IGNORED_RESPONSE_ITEMS:
        return
    else:
        st.unknown[f"response_item/{kind}"] += 1


def _str(v: Any) -> str | None:
    return v if isinstance(v, str) and v else None


def _on_call(st: _State, p: dict[str, Any], ts: str | None) -> None:
    kind = p["type"]
    call_id = _str(p.get("call_id")) or _str(p.get("id")) or f"call-{len(st.call_order) + 1}"
    name = _str(p.get("name")) or ("local_shell" if kind == "local_shell_call" else "unknown")
    args: dict[str, Any] = {}
    if kind == "function_call":
        raw = p.get("arguments")
        if isinstance(raw, dict):
            args = raw
        elif isinstance(raw, str) and raw.strip():
            try:
                val = json.loads(raw)
                args = val if isinstance(val, dict) else {"value": val}
            except ValueError:
                args = {"_raw": raw}
                st.line_warn(f"tool call {call_id} ({name}): arguments are not valid JSON")
    elif kind == "custom_tool_call":
        args = {"input": p.get("input") if isinstance(p.get("input"), str) else ""}
    else:  # local_shell_call
        action = p.get("action")
        args = dict(action) if isinstance(action, dict) else {}
    tc = ToolCall(id=call_id, name=name, arguments=args, timestamp=ts)
    st.calls[call_id] = tc
    st.call_order.append(tc)
    st.entries.append(("other", Message("assistant", "", "message", ts, [tc], id=call_id)))


def _on_output(st: _State, p: dict[str, Any]) -> None:
    call_id = _str(p.get("call_id"))
    tc = st.calls.get(call_id) if call_id else None
    if tc is None:
        st.unknown["tool output without a matching call"] += 1
        return
    text, exit_code = decode_output(p.get("output"))
    ended = st.ended.get(call_id or "")
    if exit_code is None and ended:
        exit_code = ended[0]
    tc.result = truncate_result(text)
    tc.exit_code = exit_code
    if exit_code not in (None, 0):
        tc.is_error = True
    if p.get("success") is False:
        tc.is_error = True


def _on_event(st: _State, p: dict[str, Any], ts: str | None, raw_ts: Any) -> None:
    kind = p.get("type")
    s = st.s
    if kind == "user_message":
        msg = p.get("message")
        clean = strip_injected(msg) if isinstance(msg, str) else ""
        if clean:
            st.entries.append(("user_event", Message("user", clean, "message", ts)))
    elif kind == "agent_message":
        msg = p.get("message")
        if isinstance(msg, str) and msg.strip():
            st.entries.append(("asst_event", Message("assistant", msg.strip(), "message", ts)))
    elif kind == "exec_command_end":
        cid = _str(p.get("call_id"))
        code = p.get("exit_code")
        agg = p.get("aggregated_output") or p.get("stdout") or ""
        if cid:
            st.ended[cid] = (
                code if isinstance(code, int) else None,
                agg if isinstance(agg, str) else "",
            )
            tc = st.calls.get(cid)
            if tc and tc.exit_code is None and isinstance(code, int):
                tc.exit_code = code
                tc.is_error = code != 0
    elif kind == "patch_apply_end":
        cid = _str(p.get("call_id"))
        ok = p.get("success")
        if cid:
            tc = st.calls.get(cid)
            if ok is False:
                if tc:
                    tc.is_error = True
                st.patch_changes[cid] = []
            else:
                st.patch_changes[cid] = parse_changes(p.get("changes"))
    elif kind == "token_count":
        windows = rate_windows(p.get("rate_limits"), parse_ts(raw_ts))
        if windows:
            st.last_rl = (parse_ts(raw_ts), windows)
            st.last_rl_at = ts
            _predict_limit(st, windows, ts, parse_ts(raw_ts))
    elif kind == "error":
        _on_error(st, p, ts, parse_ts(raw_ts))
    elif kind in _IGNORED_EVENTS:
        return
    else:
        st.unknown[f"event_msg/{kind}"] += 1
    _ = s


# ------------------------------------------------------------------ limits


def _event_key(window: str | None, resets: datetime | None) -> tuple[str | None, str | None]:
    return (window, str(int(resets.timestamp() // 900)) if resets else None)


def _predict_limit(
    st: _State, windows: list[dict[str, Any]], ts: str | None, dt: datetime | None
) -> None:
    """A ``token_count`` snapshot with a window at >=100 % is itself a (predicted) limit hit."""
    for w in windows:
        if w["used_percent"] is None or w["used_percent"] < 100:
            continue
        key = _event_key(w["window"], w["resets_at"])
        if key in st.limit_keys:
            continue
        st.limit_keys.append(key)
        resets = w["resets_at"]
        msg = f"Codex rate limit reached ({w['window']} window)"
        if resets:
            msg += f", resets at {iso_z(resets)}"
        st.s.limit_events.append(
            LimitEvent(
                agent=AGENT,
                message=msg,
                window=w["window"],
                resets_at=iso_z(resets) if resets else None,
                timestamp=ts,
                used_percent=float(w["used_percent"]),
            )
        )


def _on_error(st: _State, p: dict[str, Any], ts: str | None, dt: datetime | None) -> None:
    message = p.get("message") if isinstance(p.get("message"), str) else ""
    info = p.get("codex_error_info")
    code = (
        info if isinstance(info, str) else (next(iter(info), "") if isinstance(info, dict) else "")
    )
    is_limit = code == "usage_limit_exceeded" or bool(
        re.search(r"you(?:'|\u2019)ve hit your usage limit", message, re.I)
    )
    if not is_limit:
        if message:
            st.entries.append(("other", Message("system", message, "error", ts)))
        return
    st.entries.append(("other", Message("system", message, "limit", ts)))
    snap_ts, windows = st.last_rl
    near = bool(dt and snap_ts and abs((dt - snap_ts).total_seconds()) <= 600)
    exhausted = (
        [w for w in windows if w["used_percent"] is not None and w["used_percent"] >= 100]
        if near
        else []
    )
    pick = (
        max(exhausted, key=lambda w: w["resets_at"] or datetime.min.replace(tzinfo=timezone.utc))
        if exhausted
        else None
    )
    window = pick["window"] if pick else None
    resets = pick["resets_at"] if pick else None
    if resets is None:
        resets = parse_reset_text(message, dt)
        if resets is not None and not st.assumed_tz_warned:
            st.assumed_tz_warned = True
            st.warn("limit reset time parsed from locale text; naive time assumed to be local")
    ev = LimitEvent(
        agent=AGENT,
        message=message.strip()[:500],
        window=window,
        used_percent=float(pick["used_percent"]) if pick else None,
        resets_at=iso_z(resets) if resets else None,
        timestamp=ts,
    )
    # replace the predicted event that this error confirms, else append
    if pick:
        key = _event_key(pick["window"], pick["resets_at"])
        if key in st.limit_keys:
            for i in range(len(st.s.limit_events) - 1, -1, -1):
                old = st.s.limit_events[i]
                if _event_key(old.window, parse_ts(old.resets_at)) == key:
                    st.s.limit_events[i] = ev
                    return
        st.limit_keys.append(key)
    st.s.limit_events.append(ev)


# ------------------------------------------------------------------ finalisation


def _apply_usage(st: _State) -> None:
    """Newest ``token_count`` reading -> ``Session.usage_percent`` / ``usage_window`` / ``usage_at``.

    Readings below 100 % are recorded too.

    Of the windows in that snapshot, the one with the highest used percentage is reported
    (the binding constraint); ties go to ``primary``.
    """
    _, windows = st.last_rl
    if not windows:
        return
    st.s.usage_at = st.last_rl_at  # RFC 3339 (epoch numbers converted); None if the record had none
    best = max(
        windows,
        key=lambda w: (
            w["used_percent"] if w["used_percent"] is not None else -1.0,
            w["slot"] == "primary",
        ),
    )
    st.s.usage_window = best["window"]
    # ``Session.__post_init__`` clamps only at construction; clamp here so a later assignment is safe.
    st.s.usage_percent = clamp_percent(best["used_percent"])


def _finalize(st: _State) -> None:
    s = st.s
    _apply_usage(st)
    kinds = {k for k, _ in st.entries}
    keep_user = "user_event" if "user_event" in kinds else "user_resp"
    keep_asst = "asst_resp" if "asst_resp" in kinds else "asst_event"
    wanted = {keep_user, keep_asst, "other"}
    s.messages = [m for k, m in st.entries if k in wanted]
    first_user = next((m for m in s.messages if m.role == "user" and m.kind == "message"), None)
    if first_user:
        line = next((ln.strip() for ln in first_user.text.splitlines() if ln.strip()), "")
        s.title = line[:80] or None

    touches: dict[tuple[str, str], int] = {}

    def touch(path: str, action: str) -> None:
        key = (rel_path(path, s.cwd), action)
        touches[key] = touches.get(key, 0) + 1

    for tc in st.call_order:
        cmd = command_text(tc.arguments)
        patch_src = tc.arguments.get("input") if tc.name == "apply_patch" else None
        if patch_src is None and cmd and "*** Begin Patch" in cmd:
            patch_src = cmd
        if isinstance(patch_src, str):
            if tc.is_error:
                continue
            changes = st.patch_changes.get(tc.id)
            for path, action in changes if changes is not None else parse_patch(patch_src):
                touch(path, action)
            continue
        if not cmd:
            continue
        for path in shell_reads(cmd):
            touch(path, "read")
        if is_test_command(cmd):
            _add_test_run(st, tc, cmd)
    s.files_touched = [FileTouch(p, a, n) for (p, a), n in touches.items()]  # type: ignore[arg-type]

    if st.unknown:
        top = ", ".join(f"{k} x{n}" for k, n in st.unknown.most_common(10))
        s.warnings.append(f"skipped {sum(st.unknown.values())} unknown record(s): {top}")
    if st.line_warnings > MAX_LINE_WARNINGS:
        s.warnings.append(f"... and {st.line_warnings - MAX_LINE_WARNINGS} more line warning(s)")


def _add_test_run(st: _State, tc: ToolCall, cmd: str) -> None:
    if tc.result is None:
        ended = st.ended.get(tc.id)
        if ended is None:
            return  # never finished (interrupted): not a result worth reporting
        tc.result = truncate_result(ended[1])
    summary, passed, failed = summarize_test_output(tc.result)
    st.s.test_runs.append(
        TestRun(
            command=cmd,
            exit_code=tc.exit_code,
            passed=passed,
            failed=failed,
            summary=summary,
            output_tail=output_tail(tc.result),
            timestamp=tc.timestamp,
            source="session",
        )
    )
