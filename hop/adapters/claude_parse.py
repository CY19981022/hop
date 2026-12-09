"""Claude Code JSONL parsing: records -> normalised ``Session``. OWNER: module B.

Pipeline: read lenient JSONL -> pick the *current* transcript (walk ``parentUuid`` from the newest
leaf, hop over compaction boundaries, drop sidechains / abandoned branches) -> map blocks to
``Message``/``ToolCall`` -> derive files / test runs / limit events. Nothing here raises on odd input;
problems are appended to ``Session.warnings``.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from hop.adapters.claude_extract import (
    build_test_run,
    collect_file_touches,
    truncate_text,
)
from hop.model import LimitEvent, Message, Session, ToolCall

AGENT = "claude"
MAX_WARNINGS = 25

# Record types that carry no conversation content; skipped silently.
_QUIET_TYPES = {
    "file-history-snapshot", "queue-operation", "ai-title", "custom-title", "last-prompt", "mode",
    "permission-mode", "attachment", "progress", "system", "agent-name", "agent-setting", "pr-link",
    "tag", "worktree-state", "content-replacement", "summary",
}  # fmt: skip
_SYS_REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
_CMD_NAME = re.compile(r"<command-name>\s*(.*?)\s*</command-name>", re.S)
_CMD_ARGS = re.compile(r"<command-args>\s*(.*?)\s*</command-args>", re.S)
_LOCAL_STDOUT = re.compile(r"<local-command-stdout>(.*?)</local-command-stdout>", re.S)
_LEGACY_LIMIT = re.compile(r"usage limit reached\s*\|\s*(\d{9,13})", re.I)
_EXIT_CODE = re.compile(r"^Exit code (-?\d+)")


# --------------------------------------------------------------------------- reading


@dataclass
class Rec:
    idx: int
    d: dict[str, Any]

    @property
    def type(self) -> str:
        t = self.d.get("type")
        return t if isinstance(t, str) else ""

    @property
    def uuid(self) -> str | None:
        u = self.d.get("uuid")
        return u if isinstance(u, str) and u else None

    @property
    def message(self) -> dict[str, Any]:
        m = self.d.get("message")
        return m if isinstance(m, dict) else {}

    @property
    def sidechain(self) -> bool:
        return self.d.get("isSidechain") is True


class Warnings:
    """Warning collector with a cap so a corrupt file cannot flood ``Session.warnings``."""

    def __init__(self) -> None:
        self.items: list[str] = []
        self.dropped = 0

    def add(self, msg: str) -> None:
        if len(self.items) < MAX_WARNINGS:
            self.items.append(msg)
        else:
            self.dropped += 1

    def result(self) -> list[str]:
        if self.dropped:
            return [*self.items, f"... and {self.dropped} more warnings suppressed"]
        return list(self.items)


def read_records(path: Path, warn: Warnings) -> list[Rec]:
    """Parse a JSONL file; blank lines are ignored, bad lines produce a warning (never raise)."""
    import json

    recs: list[Rec] = []
    with path.open("rb") as fh:
        raw_lines = fh.readlines()
    last_nonblank = max((i for i, ln in enumerate(raw_lines) if ln.strip()), default=-1)
    for i, raw in enumerate(raw_lines):
        line = raw.decode("utf-8", errors="replace").strip().lstrip("\ufeff")
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            kind = "truncated/partial last line" if i == last_nonblank else "invalid JSON"
            warn.add(f"line {i + 1}: {kind} skipped")
            continue
        if not isinstance(obj, dict):
            warn.add(f"line {i + 1}: expected a JSON object, got {type(obj).__name__}; skipped")
            continue
        recs.append(Rec(i + 1, obj))
    return recs


# --------------------------------------------------------------------------- helpers


def iso_from_epoch(value: Any) -> str | None:
    """Epoch seconds (or ms) -> RFC 3339 UTC; ISO strings pass through; junk -> None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        v = value.strip()
        if not v:
            return None
        if v.isdigit():
            value = int(v)
        else:
            return v
    if isinstance(value, (int, float)):
        if value > 1e11:
            value = value / 1000
        try:
            dt = datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    return None


def mtime_iso(mtime: float) -> str:
    """File mtime -> RFC 3339 UTC (millisecond precision)."""
    dt = datetime.fromtimestamp(mtime, tz=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def parse_ts(value: Any) -> float | None:
    """RFC 3339 -> epoch seconds (naive treated as UTC)."""
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _str(v: Any) -> str | None:
    return v if isinstance(v, str) and v else None


def _blocks(content: Any) -> list[Any]:
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    if isinstance(content, list):
        return content
    return []


def result_text(content: Any) -> str:
    """Flatten a ``tool_result.content`` (string or list of blocks) into plain text."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for b in content:
            if isinstance(b, str):
                parts.append(b)
            elif isinstance(b, dict):
                if b.get("type") == "text" and isinstance(b.get("text"), str):
                    parts.append(b["text"])
                elif b.get("type") == "image":
                    parts.append("[image]")
                elif isinstance(b.get("text"), str):
                    parts.append(b["text"])
        return "\n".join(parts)
    return "" if content is None else str(content)


# --------------------------------------------------------------------------- current transcript


def select_mainline(recs: list[Rec], warn: Warnings) -> list[Rec]:
    """The user/assistant records of the *current* branch, oldest first."""
    convo = [r for r in recs if r.type in ("user", "assistant") and not r.sidechain]
    if not convo:
        return []
    by_uuid: dict[str, Rec] = {r.uuid: r for r in recs if r.uuid and not r.sidechain}
    with_uuid = [r for r in convo if r.uuid]
    if not with_uuid:  # very old logs: no tree, trust file order
        return convo
    if len(with_uuid) != len(convo):
        warn.add(f"{len(convo) - len(with_uuid)} user/assistant record(s) without uuid ignored")

    chain: list[Rec] = []
    seen: set[str] = set()
    cur: Rec | None = max(with_uuid, key=lambda r: r.idx)
    while cur is not None and cur.uuid and cur.uuid not in seen:
        seen.add(cur.uuid)
        chain.append(cur)
        parent = _str(cur.d.get("parentUuid")) or _str(cur.d.get("logicalParentUuid"))
        if parent is None:
            break
        nxt = by_uuid.get(parent)
        if nxt is None:
            warn.add(f"parentUuid {parent} not found; transcript starts mid-conversation")
            break
        cur = nxt
    if cur is not None and cur.uuid in seen and chain[-1] is not cur:
        warn.add("parentUuid cycle detected; transcript truncated")
    chain.reverse()
    main = [r for r in chain if r.type in ("user", "assistant")]

    # Streaming writes one line per content block of the same assistant message; siblings of a
    # tool-use line hang off the chain without being on it. Re-attach them by message.id.
    on_chain = {r.uuid for r in main}
    mids = {r.message.get("id") for r in main if r.type == "assistant" and r.message.get("id")}
    extra: dict[str, list[Rec]] = {}
    for r in convo:
        mid = r.message.get("id")
        if r.type == "assistant" and r.uuid not in on_chain and mid in mids:
            extra.setdefault(mid, []).append(r)
    if extra:
        last_pos = {}
        for i, r in enumerate(main):
            if r.type == "assistant" and r.message.get("id") in extra:
                last_pos[r.message["id"]] = i
        merged: list[Rec] = []
        for i, r in enumerate(main):
            merged.append(r)
            for mid, pos in last_pos.items():
                if pos == i:
                    merged.extend(sorted(extra[mid], key=lambda x: x.idx))
        main = merged

    # Rewound / abandoned branches that contained real user prompts.
    on_chain = {r.uuid for r in main}
    dropped = [
        r
        for r in convo
        if r.type == "user"
        and r.uuid not in on_chain
        and not r.d.get("isMeta")
        and not r.d.get("sourceToolAssistantUUID")
        and _is_prompt(r)
    ]
    if dropped:
        warn.add(f"{len(dropped)} user prompt(s) on abandoned/rewound branches ignored")
    return main


def _is_prompt(r: Rec) -> bool:
    c = r.message.get("content")
    if isinstance(c, str):
        return bool(c.strip())
    return isinstance(c, list) and any(
        isinstance(b, dict) and b.get("type") == "text" and str(b.get("text", "")).strip()
        for b in c
    )


# --------------------------------------------------------------------------- limits


def limit_info(rec: Rec) -> tuple[str | None, str | None] | None:
    """If ``rec`` is a usage-limit record return ``(window, resets_at_iso)``, else ``None``."""
    d = rec.d
    quota = d.get("quotaLimits") if isinstance(d.get("quotaLimits"), dict) else {}
    params = d.get("apiErrorParams") if isinstance(d.get("apiErrorParams"), dict) else {}
    rl = params.get("rate_limit_info") if isinstance(params.get("rate_limit_info"), dict) else {}
    text = " ".join(
        b.get("text", "")
        for b in _blocks(rec.message.get("content"))
        if isinstance(b, dict) and isinstance(b.get("text"), str)
    )
    legacy = _LEGACY_LIMIT.search(text)
    is_limit = (
        d.get("apiError") == "usage_limit_reached"
        or d.get("error") == "rate_limit"
        or (quota.get("status") == "rejected" and d.get("isApiErrorMessage") is True)
        or legacy is not None
    )
    if not is_limit:
        return None
    window = (
        _str(quota.get("rateLimitType"))
        or _str(rl.get("rateLimitType"))
        or _str(rl.get("rate_limit_type"))
    )
    reset = (
        iso_from_epoch(quota.get("resetsAt"))
        or iso_from_epoch(rl.get("resetsAt"))
        or iso_from_epoch(rl.get("resets_at"))
        or (iso_from_epoch(legacy.group(1)) if legacy else None)
    )
    return window, reset


# --------------------------------------------------------------------------- messages


def clean_user_text(text: str) -> tuple[str, str]:
    """Return ``(role, text)`` for a user string; slash commands/command output are normalised."""
    if (m := _LOCAL_STDOUT.search(text)) is not None:
        return "system", m.group(1).strip()
    if (m := _CMD_NAME.search(text)) is not None:
        args = _CMD_ARGS.search(text)
        return "user", f"{m.group(1)} {args.group(1) if args else ''}".strip()
    return "user", _SYS_REMINDER.sub("", text).strip()


class _Builder:
    def __init__(self, results: dict[str, tuple[dict[str, Any], Rec]], warn: Warnings) -> None:
        self.results = results
        self.warn = warn
        self.messages: list[Message] = []
        self.calls: list[ToolCall] = []
        self.write_kinds: dict[str, str] = {}
        self.limits: list[LimitEvent] = []
        self.unknown_blocks: Counter[str] = Counter()
        self._cur_mid: str | None = None
        self._cur: Message | None = None

    # -- user
    def user(self, rec: Rec) -> None:
        self._cur_mid = self._cur = None
        d = rec.d
        if d.get("isMeta"):
            return
        ts = _str(d.get("timestamp"))
        texts: list[str] = []
        for b in _blocks(rec.message.get("content")):
            if isinstance(b, str):
                texts.append(b)
            elif not isinstance(b, dict):
                self.unknown_blocks["<non-object>"] += 1
            elif b.get("type") == "text" and isinstance(b.get("text"), str):
                texts.append(b["text"])
            elif b.get("type") == "image":
                texts.append("[image]")
            elif b.get("type") != "tool_result":
                self.unknown_blocks[f"user block {b.get('type')!r}"] += 1
        if not texts:
            return
        if d.get("isCompactSummary"):
            self.messages.append(
                Message("system", "\n\n".join(texts).strip(), "summary", ts, id=rec.uuid)
            )
            return
        role, text = clean_user_text("\n\n".join(texts))
        if text:
            self.messages.append(Message(role, text, "message", ts, id=rec.uuid))  # type: ignore[arg-type]

    # -- assistant
    def assistant(self, rec: Rec) -> None:
        d, msg = rec.d, rec.message
        ts = _str(d.get("timestamp"))
        model = _str(msg.get("model"))
        synthetic = model == "<synthetic>"
        model = None if synthetic else model
        mid = _str(msg.get("id")) or rec.uuid

        info = limit_info(rec) if (synthetic or d.get("isApiErrorMessage")) else None
        if info is not None or d.get("isApiErrorMessage"):
            self._cur_mid = self._cur = None
            text = "\n".join(
                b["text"]
                for b in _blocks(msg.get("content"))
                if isinstance(b, dict) and isinstance(b.get("text"), str)
            ).strip()
            if info is not None:
                self.messages.append(Message("assistant", text, "limit", ts, id=rec.uuid))
                self.limits.append(LimitEvent(AGENT, text, info[0], info[1], ts))
            else:
                self.messages.append(Message("assistant", text, "error", ts, id=rec.uuid))
            return

        for b in _blocks(msg.get("content")):
            if not isinstance(b, dict):
                self.unknown_blocks["<non-object>"] += 1
                continue
            t = b.get("type")
            if t == "thinking":
                text = b.get("thinking")
                if isinstance(text, str) and text.strip():
                    self.messages.append(
                        Message("assistant", text.strip(), "thinking", ts, id=rec.uuid, model=model)
                    )
                    self._cur_mid = self._cur = None
            elif t == "redacted_thinking":
                continue
            elif t == "text":
                text = b.get("text")
                if isinstance(text, str) and text.strip():
                    cur = self._current(mid, rec, ts, model)
                    cur.text = f"{cur.text}\n\n{text.strip()}" if cur.text else text.strip()
            elif t == "tool_use":
                self._tool_use(b, mid, rec, ts, model)
            else:
                self.unknown_blocks[f"assistant block {t!r}"] += 1

    def _current(self, mid: str | None, rec: Rec, ts: str | None, model: str | None) -> Message:
        if self._cur is None or self._cur_mid != mid:
            self._cur = Message("assistant", "", "message", ts, id=mid, model=model)
            self._cur_mid = mid
            self.messages.append(self._cur)
        return self._cur

    def _tool_use(
        self, b: dict[str, Any], mid: str | None, rec: Rec, ts: str | None, model: str | None
    ) -> None:
        name = _str(b.get("name")) or "unknown"
        cid = _str(b.get("id")) or f"{rec.uuid}:{len(self.calls)}"
        args = b.get("input") if isinstance(b.get("input"), dict) else {}
        call = ToolCall(id=cid, name=name, arguments=args, timestamp=ts)
        res = self.results.get(cid)
        if res is not None:
            block, rrec = res
            call.result = truncate_text(result_text(block.get("content")))
            call.is_error = block.get("is_error") is True
            tur = rrec.d.get("toolUseResult")
            if not call.result and isinstance(tur, dict):
                call.result = truncate_text(
                    "\n".join(str(tur[k]) for k in ("stdout", "stderr") if tur.get(k))
                )
            if isinstance(tur, dict) and isinstance(tur.get("type"), str):
                self.write_kinds[cid] = tur["type"]
            if name == "Bash":
                m = _EXIT_CODE.match(call.result or "")
                call.exit_code = int(m.group(1)) if m else (None if call.is_error else 0)
        self._current(mid, rec, ts, model).tool_calls.append(call)
        self.calls.append(call)


def _collect_results(recs: list[Rec]) -> dict[str, tuple[dict[str, Any], Rec]]:
    out: dict[str, tuple[dict[str, Any], Rec]] = {}
    for r in recs:
        if r.type != "user":
            continue
        c = r.message.get("content")
        if not isinstance(c, list):
            continue
        for b in c:
            if isinstance(b, dict) and b.get("type") == "tool_result":
                tid = _str(b.get("tool_use_id"))
                if tid:
                    out[tid] = (b, r)
    return out


# --------------------------------------------------------------------------- session


def parse_session(path: Path, session_id: str | None = None) -> Session:
    """Parse one Claude Code ``<sessionId>.jsonl`` into a normalised ``Session``."""
    warn = Warnings()
    recs = read_records(path, warn)
    sid = session_id or path.stem
    main = select_mainline(recs, warn)

    b = _Builder(_collect_results(recs), warn)
    for r in main:
        (b.user if r.type == "user" else b.assistant)(r)
    for r in recs:
        if r.type not in ("user", "assistant") and r.type not in _QUIET_TYPES:
            b.unknown_blocks[f"record type {r.type or '<missing>'!r}"] += 1
    for what, n in sorted(b.unknown_blocks.items()):
        warn.add(f"unknown {what} ({n}x) skipped")

    title = None
    for r in recs:  # newest title wins
        if r.type == "ai-title" and _str(r.d.get("aiTitle")):
            title = r.d["aiTitle"]
        elif r.type == "custom-title" and _str(r.d.get("customTitle")):
            title = r.d["customTitle"]
    summaries = [r.d["summary"] for r in recs if r.type == "summary" and _str(r.d.get("summary"))]
    if title is None:
        title = summaries[-1] if summaries else _first_prompt_title(b.messages)
    pre: list[Message] = [Message("system", s, "summary") for s in summaries]
    if pre and not any(m.kind == "summary" for m in b.messages):
        b.messages[0:0] = pre

    stamped = [r for r in (main or recs) if _str(r.d.get("timestamp"))]
    all_ts = [r for r in recs if parse_ts(r.d.get("timestamp")) is not None]
    started = _str(stamped[0].d["timestamp"]) if stamped else None
    # contract v1.1: updated_at = timestamp of the LAST record; file mtime only as a fallback
    if all_ts:
        updated = all_ts[-1].d["timestamp"]
    else:
        updated = mtime_iso(path.stat().st_mtime)
        warn.add("no record timestamp found; updated_at falls back to the file mtime")
    cwd = next((r.d["cwd"] for r in (main or recs) if _str(r.d.get("cwd"))), None) or next(
        (r.d["cwd"] for r in recs if _str(r.d.get("cwd"))), None
    )
    branch = next((r.d["gitBranch"] for r in reversed(main) if _str(r.d.get("gitBranch"))), None)
    version = next((r.d["version"] for r in reversed(main) if _str(r.d.get("version"))), None)
    model = next(
        (
            m
            for r in reversed(main)
            if r.type == "assistant" and (m := _str(r.message.get("model"))) and m != "<synthetic>"
        ),
        None,
    )
    test_runs = [t for c in b.calls if (t := build_test_run(c)) is not None]
    return Session(
        agent=AGENT,
        session_id=sid,
        cwd=cwd,
        started_at=started,
        updated_at=updated,
        git_branch=branch,
        model=model,
        agent_version=version,
        title=title,
        source_path=str(path),
        messages=b.messages,
        files_touched=collect_file_touches(b.calls, b.write_kinds, cwd),
        test_runs=test_runs,
        limit_events=b.limits,
        warnings=warn.result(),
    )


def _first_prompt_title(messages: list[Message]) -> str | None:
    for m in messages:
        if m.role == "user" and m.kind == "message" and m.text.strip():
            line = " ".join(m.text.split())
            return line[:80]
    return None
