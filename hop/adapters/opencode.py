"""OpenCode adapter. OWNER: module D.

On-disk format: see docs/formats.md#opencode
  current : ~/.local/share/opencode/opencode.db   (SQLite; tables session/message/part)
  legacy  : ~/.local/share/opencode/storage/{session,message,part}/**.json
Fixtures: tests/fixtures/opencode/   Tests: tests/test_adapter_opencode.py

Read-only (SQLite ``mode=ro``). When the database and the legacy tree both exist, sessions are
de-duplicated by id and the database wins (opencode leaves the old tree behind after migrating).
Raw access lives in ``opencode_store.py``; this module converts to the Hop ``Session`` model.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
from datetime import timedelta
from pathlib import Path
from typing import Any

from hop.adapters.base import BaseAdapter, SessionNotFound, home, register
from hop.adapters.gemini_common import (
    TouchCollector,
    build_test_run,
    format_iso,
    iso_from_ms,
    parse_iso,
    resets_at_from,
    truncate_text,
)
from hop.adapters.opencode_store import (
    RawMessage,
    RawSession,
    db_load,
    db_sessions,
    has_legacy_sessions,
    legacy_load,
    legacy_sessions,
)
from hop.model import LimitEvent, Message, Session, SessionRef, TestRun, ToolCall

_LIMIT_TEXT = re.compile(
    r"rate[ _-]?limit|usage limit|quota|too many requests|resource_exhausted|overloaded_quota",
    re.I,
)
_PATCH_FILE = re.compile(r"^\*\*\* (Add|Update|Delete) File:\s*(.+?)\s*$", re.M)
_PATCH_MOVE = re.compile(r"^\*\*\* Move to:\s*(.+?)\s*$", re.M)
# part types opencode writes that carry nothing Hop needs (known => no warning)
_QUIET_PARTS = {"step-start", "step-finish", "snapshot", "compaction", "retry", "agent"}


def _s(v: Any) -> str | None:
    return v if isinstance(v, str) else None


# --------------------------------------------------------------------------- conversion


def _tool_call(part: dict[str, Any], fallback_ts: str | None) -> ToolCall:
    state = part.get("state") if isinstance(part.get("state"), dict) else {}
    status = state.get("status")
    args = state.get("input")
    if not isinstance(args, dict):
        args = {} if args is None else {"value": args}
    out = state.get("error") if status == "error" else state.get("output")
    if out is not None and not isinstance(out, str):
        out = json.dumps(out, ensure_ascii=False)
    meta = state.get("metadata") if isinstance(state.get("metadata"), dict) else {}
    code = meta.get("exit", meta.get("exitCode"))
    t = state.get("time") if isinstance(state.get("time"), dict) else {}
    return ToolCall(
        id=_s(part.get("callID")) or _s(part.get("id")) or "",
        name=_s(part.get("tool")) or "unknown",
        arguments=args,
        result=truncate_text(out) if isinstance(out, str) else None,
        is_error=status == "error",
        exit_code=code if isinstance(code, int) and not isinstance(code, bool) else None,
        timestamp=iso_from_ms(t.get("start")) or fallback_ts,
    )


def _file_effects(call: ToolCall, raw_state: dict[str, Any], touches: TouchCollector) -> None:
    name = call.name.lower()
    args = call.arguments
    path = next((args[k] for k in ("filePath", "file_path", "path") if _s(args.get(k))), None)
    if name == "bash":
        if _s(args.get("command")):
            touches.add_shell(args["command"])
    elif name == "read":
        if path:
            touches.add(path, "read")
    elif name in ("edit", "multiedit"):
        if path:
            touches.add(path, "edit")
    elif name == "write":
        if path:
            meta = raw_state.get("metadata") if isinstance(raw_state.get("metadata"), dict) else {}
            touches.add(path, "create" if meta.get("exists") is False else "edit")
    elif name in ("apply_patch", "patch"):
        meta = raw_state.get("metadata") if isinstance(raw_state.get("metadata"), dict) else {}
        files = meta.get("files")
        kinds = {"add": "create", "update": "edit", "delete": "delete", "move": "rename"}
        done = False
        for f in files if isinstance(files, list) else []:
            if isinstance(f, dict) and (p := _s(f.get("filePath")) or _s(f.get("relativePath"))):
                touches.add(p, kinds.get(str(f.get("type")), "edit"))  # type: ignore[arg-type]
                done = True
        text = _s(args.get("patchText")) or _s(args.get("patch")) or ""
        if not done and text:
            for kind, p in _PATCH_FILE.findall(text):
                touches.add(p, {"Add": "create", "Update": "edit", "Delete": "delete"}[kind])
            for p in _PATCH_MOVE.findall(text):
                touches.add(p, "rename")


def _retry_after(headers: Any) -> float | None:
    if not isinstance(headers, dict):
        return None
    low = {str(k).lower(): v for k, v in headers.items()}
    for key, scale in (("retry-after-ms", 0.001), ("retry-after", 1.0)):
        try:
            return float(low[key]) * scale
        except (KeyError, TypeError, ValueError):
            continue
    return None


def _error_message(err: dict[str, Any], ts: str | None) -> tuple[Message, LimitEvent | None]:
    name = _s(err.get("name")) or "Error"
    data = err.get("data") if isinstance(err.get("data"), dict) else {}
    msg = _s(data.get("message")) or ""
    text = f"{name}: {msg}" if msg else name
    if name == "MessageAbortedError":
        return Message(role="system", text=text, kind="error", timestamp=ts), None
    limited = data.get("statusCode") == 429 or bool(_LIMIT_TEXT.search(msg))
    if not limited:
        return Message(role="system", text=text, kind="error", timestamp=ts), None
    resets = resets_at_from(msg, ts)
    wait = _retry_after(data.get("responseHeaders"))
    base = parse_iso(ts)
    if wait is not None and base is not None:
        resets = format_iso(base + timedelta(seconds=wait))
    event = LimitEvent(
        agent="opencode", message=text.strip()[:500], window=None, resets_at=resets, timestamp=ts
    )
    return Message(role="system", text=text, kind="limit", timestamp=ts), event


def build_session(
    raw: RawSession, raw_msgs: list[RawMessage], warnings: list[str], cwd_hint: str | None = None
) -> Session:
    cwd = raw.directory or cwd_hint
    messages: list[Message] = []
    touches = TouchCollector(cwd)
    tests: list[TestRun] = []
    limits: list[LimitEvent] = []
    model: str | None = None
    user_model: str | None = None
    unknown: set[str] = set()

    for rm in raw_msgs:
        d = rm.data
        role = d.get("role")
        t = d.get("time") if isinstance(d.get("time"), dict) else {}
        ts = iso_from_ms(t.get("created")) or iso_from_ms(rm.created)
        if role == "user":
            if isinstance(d.get("model"), dict):
                user_model = _s(d["model"].get("modelID")) or user_model
            texts: list[str] = []
            for p in rm.parts:
                ptype = p.get("type")
                if ptype == "text" and not p.get("ignored") and _s(p.get("text")):
                    texts.append(p["text"])
                elif ptype == "file":
                    texts.append(
                        f"[attached file: {_s(p.get('filename')) or _s(p.get('url')) or '?'}]"
                    )
                elif ptype not in ("text", *_QUIET_PARTS):
                    unknown.add(str(ptype))
            text = "\n".join(texts)
            if text.strip():
                messages.append(Message(role="user", text=text, timestamp=ts, id=rm.id))
        elif role == "assistant":
            mdl = _s(d.get("modelID"))
            model = mdl or model
            texts = []
            calls: list[ToolCall] = []
            thinking: list[Message] = []
            for p in rm.parts:
                ptype = p.get("type")
                if ptype == "text":
                    if not p.get("ignored") and _s(p.get("text")):
                        texts.append(p["text"])
                elif ptype == "reasoning":
                    if _s(p.get("text")) and p["text"].strip():
                        pt = p.get("time") if isinstance(p.get("time"), dict) else {}
                        thinking.append(
                            Message(
                                role="assistant",
                                text=p["text"],
                                kind="thinking",
                                timestamp=iso_from_ms(pt.get("start")) or ts,
                                id=_s(p.get("id")),
                                model=mdl,
                            )
                        )
                elif ptype == "tool":
                    call = _tool_call(p, ts)
                    calls.append(call)
                    state = p.get("state") if isinstance(p.get("state"), dict) else {}
                    if not call.is_error:
                        _file_effects(call, state, touches)
                        cmd = call.arguments.get("command")
                        if call.name.lower() == "bash" and isinstance(cmd, str):
                            out = _s(state.get("output"))
                            tr = build_test_run(cmd, out, call.exit_code, call.timestamp)
                            if tr:
                                tests.append(tr)
                elif ptype == "patch":
                    for f in p.get("files") or []:
                        if isinstance(f, str):
                            touches.add(f, "edit")
                elif ptype == "subtask":
                    texts.append(
                        f"[subtask: {_s(p.get('description')) or _s(p.get('prompt')) or ''}]"
                    )
                elif ptype not in _QUIET_PARTS and ptype != "file":
                    unknown.add(str(ptype))
            messages.extend(thinking)
            text = "\n".join(texts)
            if text.strip() or calls:
                messages.append(
                    Message(
                        role="assistant",
                        text=text,
                        kind="summary" if d.get("summary") is True else "message",
                        timestamp=ts,
                        tool_calls=calls,
                        id=rm.id,
                        model=mdl,
                    )
                )
            if isinstance(d.get("error"), dict):
                end = iso_from_ms(t.get("completed")) or ts
                emsg, event = _error_message(d["error"], end)
                emsg.id = f"{rm.id}#error"
                messages.append(emsg)
                if event:
                    limits.append(event)
        else:
            unknown.add(f"role={role}")
    for u in sorted(unknown):
        warnings.append(f"unknown part/message type {u!r} skipped")

    return Session(
        agent="opencode",
        session_id=raw.id,
        cwd=cwd,
        started_at=iso_from_ms(raw.created),
        updated_at=iso_from_ms(raw.updated),
        model=model or raw.model or user_model,
        agent_version=raw.version,
        title=raw.title,
        source_path=raw.source,
        messages=messages,
        files_touched=touches.result(),
        test_runs=tests,
        limit_events=limits,
        warnings=warnings,
    )


# --------------------------------------------------------------------------- adapter


def _norm(p: str | Path) -> str:
    return os.path.normpath(str(p))


@register
class OpenCodeAdapter(BaseAdapter):
    name = "opencode"
    display_name = "OpenCode"
    binary = "opencode"
    implemented = True

    def default_root(self) -> Path:
        xdg = os.environ.get("XDG_DATA_HOME")
        return (Path(xdg) if xdg else home() / ".local" / "share") / "opencode"

    # -- locating stores ------------------------------------------------------------
    def _db_paths(self) -> list[Path]:
        """``$OPENCODE_DB`` (if a real file), else ``opencode.db``, else channel ``opencode-*.db``."""
        env = os.environ.get("OPENCODE_DB")
        if env and env != ":memory:":
            p = Path(env)
            p = p if p.is_absolute() else self.root / p
            if p.is_file():
                return [p]
        main = self.root / "opencode.db"
        if main.is_file():
            return [main]
        try:
            return sorted(p for p in self.root.glob("opencode-*.db") if p.is_file())
        except OSError:
            return []

    @property
    def _storage(self) -> Path:
        return self.root / "storage"

    def _all_raw(self) -> list[tuple[RawSession, Path | None]]:
        """Every session (db first, then legacy-only ones); ``Path`` is the db it lives in."""
        seen: dict[str, tuple[RawSession, Path | None]] = {}
        for db in self._db_paths():
            for s in db_sessions(db):
                seen.setdefault(s.id, (s, db))
        for s in legacy_sessions(self._storage):
            seen.setdefault(s.id, (s, None))
        return list(seen.values())

    def detect(self) -> bool:
        """True only if a real session exists (an empty ``log/`` + ``repos/`` dir is not a store)."""
        if not self.root.is_dir():
            return False
        if any(db_sessions(db) for db in self._db_paths()):
            return True
        return has_legacy_sessions(self._storage)

    # -- read side ------------------------------------------------------------------
    def list_sessions(self, cwd: Path | None = None) -> list[SessionRef]:
        wanted: set[str] = set()
        if cwd is not None:
            wanted.add(_norm(cwd))
            with contextlib.suppress(OSError):
                wanted.add(_norm(cwd.resolve()))
        refs = []
        for s, _ in self._all_raw():
            if s.parent_id:  # subagent session
                continue
            if wanted and (not s.directory or _norm(s.directory) not in wanted):
                continue
            refs.append(
                SessionRef(
                    agent="opencode",
                    session_id=s.id,
                    cwd=s.directory,
                    updated_at=iso_from_ms(s.updated) or iso_from_ms(s.created),
                    title=s.title,
                    path=s.source,
                )
            )
        refs.sort(key=lambda r: (r.updated_at or "", r.session_id), reverse=True)
        return refs

    def load(self, session_id: str) -> Session:
        want = session_id.strip()
        cands = [(s, db) for s, db in self._all_raw() if want and s.id.startswith(want)]
        exact = [c for c in cands if c[0].id == want]
        if exact:
            cands = exact
        if not cands:
            raise SessionNotFound(f"opencode session {session_id!r} not found")
        if len(cands) > 1:
            raise SessionNotFound(f"opencode session prefix {session_id!r} is ambiguous")
        raw, db = cands[0]
        if db is not None:
            msgs, warnings = db_load(db, raw.id)
        else:
            msgs, warnings = legacy_load(self._storage, raw.id)
        return build_session(raw, msgs, warnings)
