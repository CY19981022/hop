"""Gemini CLI adapter. OWNER: module D.

On-disk format: see docs/formats.md#gemini-cli
  ~/.gemini/tmp/<project>/chats/session-<ts>-<id8>.json|.jsonl
Fixtures: tests/fixtures/gemini/   Tests: tests/test_adapter_gemini.py

Read-only. Replay semantics for the append-only ``.jsonl`` form mirror gemini-cli's
``ChatRecordingService`` / ``createJsonlRecordAccumulator`` (``$set``, ``$rewindTo``, ``$patch``
with ``updates`` / ``removeIds`` / ``orderIds``): rewound messages are *not* resurrected.

Project dir -> cwd (verified in gemini-cli 0.72.1 ``Storage`` / ``ProjectRegistry``): the project
dir is a slug (older: sha256 of the cwd); it holds a ``.project_root`` ownership marker with the
real cwd, and ``~/.gemini/projects.json`` maps ``{cwd: slug}``.  The marker is authoritative,
``projects.json`` is the fallback, and ``projectHash == sha256(cwd)`` is used for cwd filtering.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from hop.adapters.base import BaseAdapter, SessionNotFound, home, register
from hop.adapters.gemini_common import (
    TouchCollector,
    build_test_run,
    resets_at_from,
    truncate_text,
)
from hop.model import LimitEvent, Message, Session, SessionRef, ToolCall

_LIMIT_RE = re.compile(
    r"RESOURCE_EXHAUSTED|exhausted your (?:capacity|daily quota) on this model|quota exceeded"
    r"|MODEL_CAPACITY_EXHAUSTED|QUOTA_EXHAUSTED|TerminalQuotaError",
    re.I,
)
_EXIT_CODE = re.compile(r"^Exit Code:\s*(-?\d+)\s*$", re.M)
_SHELL_OUTPUT = re.compile(r"^Output:[ \t]?(.*?)(?=^Error:|^Exit Code:|^Signal:|\Z)", re.M | re.S)
_SHELL_TOOLS = {"run_shell_command", "shell", "execute_command"}
_READ_TOOLS = {"read_file", "read_many_files", "view_file"}
_EDIT_TOOLS = {"replace", "edit", "edit_file", "smart_edit"}
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


# --------------------------------------------------------------------------- JSON helpers


def _text_of(content: Any) -> str:
    """Plain text of Gemini ``content`` (string, ``[{text}]`` parts, or a single part)."""
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        content = [content]
    if isinstance(content, list):
        out = []
        for part in content:
            if isinstance(part, str):
                out.append(part)
            elif isinstance(part, dict) and isinstance(part.get("text"), str):
                out.append(part["text"])
        return "".join(out)
    return ""


def _result_text(call: dict[str, Any]) -> str | None:
    """Stringify a tool call ``result`` (``[{functionResponse:{response:{output}}}]``)."""
    res = call.get("result")
    pieces: list[str] = []
    items = res if isinstance(res, list) else [res] if res is not None else []
    for it in items:
        if isinstance(it, str):
            pieces.append(it)
        elif isinstance(it, dict):
            fr = it.get("functionResponse")
            if isinstance(fr, dict):
                resp = fr.get("response")
                if isinstance(resp, dict):
                    for key in ("output", "error", "content"):
                        if isinstance(resp.get(key), str):
                            pieces.append(resp[key])
                            break
                    else:
                        pieces.append(json.dumps(resp, ensure_ascii=False))
                elif resp is not None:
                    pieces.append(str(resp))
            elif isinstance(it.get("text"), str):
                pieces.append(it["text"])
    if pieces:
        return truncate_text("\n".join(pieces))
    rd = call.get("resultDisplay")
    if isinstance(rd, str) and rd:
        return truncate_text(rd)
    return None if res is None else ""


# --------------------------------------------------------------------------- replay


def replay_jsonl(lines: list[str]) -> tuple[dict[str, Any], list[dict[str, Any]], list[str]]:
    """Fold an append-only chat log into ``(metadata, messages, warnings)``."""
    meta: dict[str, Any] = {}
    messages: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []

    def patch_one(p: dict[str, Any]) -> None:
        existing = messages.get(p.get("id", ""))
        if existing is None:
            return
        if "content" in p and p["content"] is not None:
            existing["content"] = p["content"]
        if isinstance(p.get("toolCalls"), list) and isinstance(existing.get("toolCalls"), list):
            for tp in p["toolCalls"]:
                if not isinstance(tp, dict) or "result" not in tp:
                    continue
                for tc in existing["toolCalls"]:
                    if isinstance(tc, dict) and tc.get("id") == tp.get("id"):
                        tc["result"] = tp["result"]

    for n, raw in enumerate(lines, 1):
        if not raw.strip():
            continue
        try:
            rec = json.loads(raw)
        except json.JSONDecodeError:
            warnings.append(f"line {n}: unparsable JSON skipped (truncated or corrupt)")
            continue
        if not isinstance(rec, dict):
            warnings.append(f"line {n}: non-object record skipped")
            continue
        rewind = rec.get("$rewindTo")
        patch = rec.get("$patch")
        setter = rec.get("$set")
        if isinstance(rewind, str):
            if rewind in messages:
                keep: dict[str, dict[str, Any]] = {}
                for mid, m in messages.items():
                    if mid == rewind:
                        break
                    keep[mid] = m
                messages.clear()
                messages.update(keep)
            else:
                messages.clear()  # gemini-cli: unknown rewind target wipes the transcript
        elif isinstance(patch, dict):
            if isinstance(patch.get("id"), str):
                patch_one(patch)
            for u in patch.get("updates") or []:
                if isinstance(u, dict) and isinstance(u.get("id"), str):
                    patch_one(u)
            for rid in patch.get("removeIds") or []:
                if isinstance(rid, str):
                    messages.pop(rid, None)
            order = patch.get("orderIds")
            if isinstance(order, list):
                ordered = [(i, messages[i]) for i in order if isinstance(i, str) and i in messages]
                names = {i for i, _ in ordered}
                prefix = [(i, m) for i, m in messages.items() if i not in names]
                messages.clear()
                messages.update(prefix)
                messages.update(ordered)
        elif isinstance(rec.get("id"), str) and "$patch" not in rec:
            messages[rec["id"]] = rec  # add or replace (keeps original position on replace)
        elif isinstance(setter, dict):
            if isinstance(setter.get("messages"), list):
                messages.clear()
                for m in setter["messages"]:
                    if isinstance(m, dict) and isinstance(m.get("id"), str):
                        messages[m["id"]] = m
            meta.update({k: v for k, v in setter.items() if k != "messages"})
        elif isinstance(rec.get("sessionId"), str) and isinstance(rec.get("projectHash"), str):
            for m in rec.get("messages") or []:
                if isinstance(m, dict) and isinstance(m.get("id"), str):
                    messages[m["id"]] = m
            meta.update({k: v for k, v in rec.items() if k != "messages"})
        else:
            warnings.append(f"line {n}: unknown record skipped")
    return meta, list(messages.values()), warnings


def read_chat_file(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]], list[str]]:
    """Parse one chat file (legacy ``.json`` object or modern ``.jsonl``). Never raises."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return {}, [], [f"{path.name}: unreadable ({exc.__class__.__name__})"]
    warnings: list[str] = []
    if path.suffix == ".json":
        try:
            obj = json.loads(text)
        except json.JSONDecodeError:
            warnings.append(f"{path.name}: not valid JSON, trying line-wise replay")
        else:
            if isinstance(obj, dict):
                msgs = [m for m in obj.get("messages") or [] if isinstance(m, dict)]
                bad = len(obj.get("messages") or []) - len(msgs)
                if bad:
                    warnings.append(f"{path.name}: {bad} non-object message(s) skipped")
                return {k: v for k, v in obj.items() if k != "messages"}, msgs, warnings
            warnings.append(f"{path.name}: top-level JSON is not an object")
            return {}, [], warnings
    meta, msgs, w = replay_jsonl(text.splitlines())
    return meta, msgs, warnings + w


# --------------------------------------------------------------------------- conversion


def _tool_call(raw: dict[str, Any]) -> ToolCall:
    name = str(raw.get("name") or raw.get("displayName") or "unknown")
    args = raw.get("args")
    if not isinstance(args, dict):
        args = {} if args is None else {"value": args}
    result = _result_text(raw)
    exit_code = None
    if name in _SHELL_TOOLS and result:
        codes = _EXIT_CODE.findall(result)
        exit_code = int(codes[-1]) if codes else None
    ts = raw.get("timestamp")
    return ToolCall(
        id=str(raw.get("id") or ""),
        name=name,
        arguments=args,
        result=result,
        is_error=raw.get("status") == "error",
        exit_code=exit_code,
        timestamp=ts if isinstance(ts, str) else None,
    )


def _shell_output(result: str | None) -> str | None:
    if result is None:
        return None
    m = _SHELL_OUTPUT.search(result)
    out = m.group(1).rstrip("\n") if m else result
    return "" if out.strip() == "(none)" else out


def _path_arg(args: dict[str, Any]) -> str | None:
    for k in ("file_path", "absolute_path", "path", "filePath"):
        v = args.get(k)
        if isinstance(v, str) and v:
            return v
    return None


def _collect_effects(calls: list[ToolCall], touches: TouchCollector, tests: list) -> None:
    for c in calls:
        if c.is_error:
            continue
        if c.name in _SHELL_TOOLS:
            cmd = c.arguments.get("command")
            if isinstance(cmd, str):
                touches.add_shell(cmd)
                tr = build_test_run(cmd, _shell_output(c.result), c.exit_code, c.timestamp)
                if tr:
                    tests.append(tr)
        elif c.name == "read_many_files":
            paths = c.arguments.get("paths") or c.arguments.get("include") or []
            for p in paths if isinstance(paths, list) else []:
                if isinstance(p, str) and not any(ch in p for ch in "*?[{"):
                    touches.add(p, "read")
        elif c.name in _READ_TOOLS:
            if p := _path_arg(c.arguments):
                touches.add(p, "read")
        elif c.name == "write_file":
            if p := _path_arg(c.arguments):
                overwrote = "overwrote" in (c.result or "").lower()
                touches.add(p, "edit" if overwrote else "create")
        elif c.name in _EDIT_TOOLS and (p := _path_arg(c.arguments)):
            touches.add(p, "edit")


def build_session(
    meta: dict[str, Any],
    raw_messages: list[dict[str, Any]],
    *,
    cwd: str | None,
    source: Path,
    warnings: list[str],
) -> Session:
    messages: list[Message] = []
    touches = TouchCollector(cwd)
    tests: list = []
    limits: list[LimitEvent] = []
    model: str | None = None
    unknown: set[str] = set()

    for m in raw_messages:
        mtype = m.get("type")
        mid = m.get("id") if isinstance(m.get("id"), str) else None
        ts = m.get("timestamp") if isinstance(m.get("timestamp"), str) else None
        text = _text_of(m.get("content"))
        if mtype == "user":
            if text.strip():
                messages.append(Message(role="user", text=text, timestamp=ts, id=mid))
        elif mtype == "gemini":
            thoughts = [t for t in m.get("thoughts") or [] if isinstance(t, dict)]
            if thoughts:
                body = "\n".join(
                    f"{t.get('subject') or ''}: {t.get('description') or ''}".strip(": ")
                    for t in thoughts
                )
                tts = thoughts[0].get("timestamp")
                messages.append(
                    Message(
                        role="assistant",
                        text=body,
                        kind="thinking",
                        timestamp=tts if isinstance(tts, str) else ts,
                        id=f"{mid}#thoughts" if mid else None,
                    )
                )
            calls = [_tool_call(tc) for tc in m.get("toolCalls") or [] if isinstance(tc, dict)]
            _collect_effects(calls, touches, tests)
            mdl = m.get("model") if isinstance(m.get("model"), str) else None
            model = mdl or model
            if text.strip() or calls:
                messages.append(
                    Message(
                        role="assistant",
                        text=text,
                        timestamp=ts,
                        tool_calls=calls,
                        id=mid,
                        model=mdl,
                    )
                )
        elif mtype == "error":
            is_limit = bool(_LIMIT_RE.search(text))
            messages.append(
                Message(
                    role="system",
                    text=text,
                    kind="limit" if is_limit else "error",
                    timestamp=ts,
                    id=mid,
                )
            )
            if is_limit:
                limits.append(
                    LimitEvent(
                        agent="gemini",
                        message=text.strip()[:500],
                        window="daily" if re.search(r"daily quota", text, re.I) else None,
                        resets_at=resets_at_from(text, ts),
                        timestamp=ts,
                    )
                )
        elif mtype in ("info", "warning"):
            if text.strip():
                messages.append(Message(role="system", text=text, timestamp=ts, id=mid))
        else:
            unknown.add(str(mtype))
    for t in sorted(unknown):
        warnings.append(f"unknown message type {t!r} skipped")

    first_user = next((x.text for x in messages if x.role == "user"), "")
    summary = meta.get("summary") if isinstance(meta.get("summary"), str) else None
    title = summary or (first_user.strip().splitlines()[0][:80] if first_user.strip() else None)
    sid = str(meta.get("sessionId") or "")
    return Session(
        agent="gemini",
        session_id=sid,
        cwd=cwd,
        started_at=meta.get("startTime") if isinstance(meta.get("startTime"), str) else None,
        updated_at=meta.get("lastUpdated") if isinstance(meta.get("lastUpdated"), str) else None,
        model=model,
        title=title,
        source_path=str(source),
        messages=messages,
        files_touched=touches.result(),
        test_runs=tests,
        limit_events=limits,
        warnings=warnings,
    )


# --------------------------------------------------------------------------- adapter


def _norm(p: str | Path) -> str:
    return os.path.normpath(str(p))


def _sha(p: str) -> str:
    return hashlib.sha256(p.encode("utf-8")).hexdigest()


@register
class GeminiAdapter(BaseAdapter):
    name = "gemini"
    display_name = "Gemini CLI"
    binary = "gemini"
    implemented = True

    def default_root(self) -> Path:
        # gemini-cli: $GEMINI_CLI_HOME replaces the home dir; data lives in <home>/.gemini/tmp
        base = os.environ.get("GEMINI_CLI_HOME")
        return (Path(base) if base else home()) / ".gemini" / "tmp"

    # -- discovery ------------------------------------------------------------------
    def _chat_files(self, *, subagents: bool = False) -> Iterator[tuple[Path, Path]]:
        """Yield ``(project_dir, chat_file)`` for every chat log under the root."""
        try:
            projects = sorted(p for p in self.root.iterdir() if p.is_dir())
        except OSError:
            return
        for proj in projects:
            chats = proj / "chats"
            try:
                entries = sorted(chats.iterdir())
            except OSError:
                continue
            for e in entries:
                if e.is_file() and e.suffix in (".json", ".jsonl"):
                    yield proj, e
                elif subagents and e.is_dir():
                    try:
                        subs = sorted(e.iterdir())
                    except OSError:
                        continue
                    for s in subs:
                        if s.is_file() and s.suffix in (".json", ".jsonl"):
                            yield proj, s

    def detect(self) -> bool:
        if not self.root.is_dir():
            return False
        return next(self._chat_files(), None) is not None

    def _registry(self) -> dict[str, str]:
        """slug -> cwd from ``projects.json`` (sits next to ``tmp/``)."""
        try:
            data = json.loads((self.root.parent / "projects.json").read_text(encoding="utf-8"))
            projects = data.get("projects", {}) if isinstance(data, dict) else {}
            return {v: k for k, v in projects.items() if isinstance(k, str) and isinstance(v, str)}
        except (OSError, ValueError, AttributeError):
            return {}

    def project_cwd(self, project_dir: Path, registry: dict[str, str] | None = None) -> str | None:
        """Real cwd of a ``tmp/<slug-or-hash>`` dir: ``.project_root`` marker, then projects.json."""
        try:
            marker = (project_dir / ".project_root").read_text(encoding="utf-8").strip()
            if marker:
                return marker
        except OSError:
            pass
        reg = self._registry() if registry is None else registry
        return reg.get(project_dir.name)

    @staticmethod
    def _matches(cwd: str | None, hash_: str | None, wanted: Path) -> bool:
        cands = {_norm(wanted)}
        with contextlib.suppress(OSError):
            cands.add(_norm(wanted.resolve()))
        if cwd and _norm(cwd) in cands:
            return True
        return bool(hash_) and hash_ in {_sha(c) for c in cands}

    def list_sessions(self, cwd: Path | None = None) -> list[SessionRef]:
        registry = self._registry()
        best: dict[str, tuple[float, SessionRef]] = {}
        for proj, f in self._chat_files():
            meta, msgs, _ = read_chat_file(f)
            sid = meta.get("sessionId")
            if not isinstance(sid, str) or meta.get("kind") == "subagent":
                continue
            if not any(m.get("type") in ("user", "gemini") for m in msgs):
                continue  # metadata-only shell of a session (gemini hides these too)
            pcwd = self.project_cwd(proj, registry)
            ph = meta.get("projectHash") if isinstance(meta.get("projectHash"), str) else None
            if cwd is not None:
                if not self._matches(pcwd, ph, cwd):
                    continue
                pcwd = pcwd or str(cwd)
            first = next((_text_of(m.get("content")) for m in msgs if m.get("type") == "user"), "")
            summary = meta.get("summary") if isinstance(meta.get("summary"), str) else None
            title = summary or (first.strip().splitlines()[0][:80] if first.strip() else None)
            try:
                mtime = f.stat().st_mtime
            except OSError:
                mtime = 0.0
            upd = meta.get("lastUpdated") if isinstance(meta.get("lastUpdated"), str) else None
            ref = SessionRef("gemini", sid, pcwd, upd, title, str(f))
            if sid not in best or mtime >= best[sid][0]:
                best[sid] = (mtime, ref)
        refs = [r for _, r in best.values()]
        refs.sort(key=lambda r: (r.updated_at or "", r.session_id), reverse=True)
        return refs

    def load(self, session_id: str) -> Session:
        registry = self._registry()
        want = session_id.strip()
        found: list[tuple[float, Path, Path, dict[str, Any]]] = []
        for narrow in (True, False):  # filename hint first, then a full metadata scan
            for proj, f in self._chat_files(subagents=True):
                if narrow and (len(want) < 8 or want[:8] not in f.name):
                    continue
                meta, _, _ = read_chat_file(f)
                sid = meta.get("sessionId")
                if isinstance(sid, str) and want and sid.startswith(want):
                    try:
                        mtime = f.stat().st_mtime
                    except OSError:
                        mtime = 0.0
                    found.append((mtime, proj, f, meta))
            if found:
                break
        if not found:
            raise SessionNotFound(f"gemini session {session_id!r} not found")
        ids = {m["sessionId"] for _, _, _, m in found}
        exact = [x for x in found if x[3]["sessionId"] == want]
        if exact:
            found = exact
        elif len(ids) > 1:
            raise SessionNotFound(f"gemini session prefix {session_id!r} is ambiguous")
        _, proj, f, _ = max(found, key=lambda x: x[0])
        meta, msgs, warnings = read_chat_file(f)
        return build_session(
            meta, msgs, cwd=self.project_cwd(proj, registry), source=f, warnings=warnings
        )
