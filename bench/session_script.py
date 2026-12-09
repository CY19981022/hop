"""Scripted agent-A sessions -> normalised ``Session`` and Claude-Code-native JSONL. OWNER: module H.

A task's ``session.json`` is a compact script::

    {"agent": "claude", "title": ..., "git_branch": ..., "steps": [
        {"user": "text"}, {"assistant": "text"},
        {"bash": "cmd", "out": "stdout", "exit": 1},
        {"read": "path", "out": "..."}, {"edit": "path", "old": "...", "new": "..."},
        {"write": "path", "content": "..."},
        {"limit": "You've hit your session limit ...", "window": "five_hour"}]}

Two renderings are provided:

* :func:`to_session` builds a ``hop.model.Session`` directly (what an adapter *should* produce);
* :func:`to_claude_records` writes the same story in the real Claude Code JSONL format described in
  docs/formats.md, so the Claude adapter (module B) can be exercised end to end.

All content is invented.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from hop.model import FileTouch, LimitEvent, Message, Session, TestRun, ToolCall

START = datetime(2026, 12, 7, 1, 14, 20, tzinfo=timezone.utc)
CLAUDE_VERSION = "2.1.337"
CLAUDE_MODEL = "claude-sonnet-4-5"
_TOOL_NAME = {"bash": "Bash", "read": "Read", "edit": "Edit", "write": "Write"}


def load_script(path: Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _kind(step: dict[str, Any]) -> str:
    for k in ("user", "assistant", "bash", "read", "edit", "write", "limit"):
        if k in step:
            return k
    raise ValueError(f"unknown session step: {step!r}")


def _ts(i: int) -> str:
    return (
        (START + timedelta(seconds=10 * i))
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def _abs(cwd: str, path: str) -> str:
    return path if path.startswith("/") else f"{cwd.rstrip('/')}/{path}"


def _tool_input(step: dict[str, Any], cwd: str) -> dict[str, Any]:
    kind = _kind(step)
    if kind == "bash":
        return {"command": step["bash"]}
    if kind == "read":
        return {"file_path": _abs(cwd, step["read"])}
    if kind == "edit":
        return {
            "file_path": _abs(cwd, step["edit"]),
            "old_string": step["old"],
            "new_string": step["new"],
        }
    return {"file_path": _abs(cwd, step["write"]), "content": step["content"]}


def _tool_output(step: dict[str, Any]) -> str:
    kind = _kind(step)
    if kind == "edit":
        return f"The file {step['edit']} has been updated."
    if kind == "write":
        return f"File created successfully at: {step['write']}"
    return step.get("out", "")


_PASSED = re.compile(r"(\d+) passed")
_FAILED = re.compile(r"(\d+) failed")


def _test_run(step: dict[str, Any], ts: str) -> TestRun:
    out = step.get("out", "")
    lines = [ln for ln in out.splitlines() if ln.strip()]
    passed, failed = _PASSED.search(out), _FAILED.search(out)
    return TestRun(
        command=step["bash"],
        exit_code=step.get("exit", 0),
        passed=int(passed.group(1)) if passed else 0,
        failed=int(failed.group(1)) if failed else 0,
        summary=lines[-1] if lines else "",
        output_tail="\n".join(lines[-40:]),
        timestamp=ts,
        source="session",
    )


def to_session(script: dict[str, Any], cwd: str, session_id: str = "bench-session") -> Session:
    """Normalised session as a perfect adapter would produce it."""
    agent = script.get("agent", "claude")
    s = Session(
        agent=agent,
        session_id=session_id,
        cwd=cwd,
        started_at=_ts(0),
        git_branch=script.get("git_branch"),
        model=CLAUDE_MODEL,
        agent_version=CLAUDE_VERSION,
        title=script.get("title"),
    )
    touches: dict[tuple[str, str], FileTouch] = {}
    for i, step in enumerate(script["steps"]):
        ts, kind = _ts(i), _kind(step)
        s.updated_at = ts
        if kind in ("user", "assistant"):
            s.messages.append(Message(role=kind, text=step[kind], timestamp=ts))
        elif kind == "limit":
            s.messages.append(
                Message(role="assistant", text=step["limit"], kind="limit", timestamp=ts)
            )
            s.limit_events.append(
                LimitEvent(
                    agent=agent, message=step["limit"], window=step.get("window"), timestamp=ts
                )
            )
        else:
            call = ToolCall(
                id=f"toolu_{i:02d}",
                name=_TOOL_NAME[kind],
                arguments=_tool_input(step, cwd),
                result=_tool_output(step),
                is_error=step.get("exit", 0) != 0 if kind == "bash" else False,
                exit_code=step.get("exit") if kind == "bash" else None,
                timestamp=ts,
            )
            s.messages.append(Message(role="assistant", tool_calls=[call], timestamp=ts))
            if kind == "bash" and "pytest" in step["bash"]:
                s.test_runs.append(_test_run(step, ts))
            if kind in ("read", "edit", "write"):
                action = {"read": "read", "edit": "edit", "write": "create"}[kind]
                path = step[kind]
                key = (path, action)
                if key in touches:
                    touches[key].count += 1
                else:
                    touches[key] = FileTouch(path=path, action=action)  # type: ignore[arg-type]
    s.files_touched = list(touches.values())
    return s


def _uuid(n: int) -> str:
    return f"00000000-0000-4000-8000-{n:012d}"


def to_claude_records(
    script: dict[str, Any], cwd: str, session_id: str = "3f2a9c1e-7b64-4d0a-9a51-0c1d2e3f4a5b"
) -> list[dict[str, Any]]:
    """Records in Claude Code's JSONL layout (one line per content block, uuid/parentUuid chain)."""
    base = {
        "isSidechain": False,
        "userType": "external",
        "cwd": cwd,
        "sessionId": session_id,
        "version": CLAUDE_VERSION,
        "gitBranch": script.get("git_branch", "main"),
    }
    out: list[dict[str, Any]] = []
    n = 0
    parent: str | None = None

    def add(rec: dict[str, Any]) -> None:
        nonlocal n, parent
        n += 1
        rec = {**base, "parentUuid": parent, **rec, "uuid": _uuid(n)}
        out.append(rec)
        parent = rec["uuid"]

    usage = {"input_tokens": 1200, "output_tokens": 160, "cache_read_input_tokens": 9000}
    for i, step in enumerate(script["steps"]):
        ts, kind = _ts(i), _kind(step)
        mid = f"msg_{i:02d}"
        if kind == "user":
            add(
                {
                    "type": "user",
                    "message": {"role": "user", "content": step["user"]},
                    "timestamp": ts,
                }
            )
        elif kind == "assistant":
            msg = {
                "id": mid,
                "type": "message",
                "role": "assistant",
                "model": CLAUDE_MODEL,
                "content": [{"type": "text", "text": step["assistant"]}],
                "usage": usage,
            }
            add({"type": "assistant", "message": msg, "timestamp": ts})
        elif kind == "limit":
            msg = {
                "id": "msg_syn",
                "model": "<synthetic>",
                "role": "assistant",
                "stop_reason": "stop_sequence",
                "content": [{"type": "text", "text": step["limit"]}],
                "usage": {"input_tokens": 0, "output_tokens": 0},
            }
            add(
                {
                    "type": "assistant",
                    "message": msg,
                    "timestamp": ts,
                    "error": "rate_limit",
                    "isApiErrorMessage": True,
                    "apiErrorStatus": 429,
                    "apiError": "usage_limit_reached",
                    "quotaLimits": {
                        "status": "rejected",
                        "resetsAt": 1796640000,
                        "rateLimitType": step.get("window", "five_hour"),
                    },
                }
            )
        else:
            tid = f"toolu_{i:02d}"
            block = {
                "type": "tool_use",
                "id": tid,
                "name": _TOOL_NAME[kind],
                "input": _tool_input(step, cwd),
            }
            msg = {
                "id": mid,
                "type": "message",
                "role": "assistant",
                "model": CLAUDE_MODEL,
                "content": [block],
                "stop_reason": "tool_use",
                "usage": usage,
            }
            add({"type": "assistant", "message": msg, "timestamp": ts})
            result = {
                "type": "tool_result",
                "tool_use_id": tid,
                "content": _tool_output(step),
                "is_error": kind == "bash" and step.get("exit", 0) != 0,
            }
            add(
                {
                    "type": "user",
                    "message": {"role": "user", "content": [result]},
                    "timestamp": _ts(i),
                    "sourceToolAssistantUUID": _uuid(n - 1),
                }
            )
    return out


def write_claude_session(
    script: dict[str, Any],
    cwd: str,
    root: Path,
    session_id: str = "3f2a9c1e-7b64-4d0a-9a51-0c1d2e3f4a5b",
) -> Path:
    """Write the JSONL under ``root/<slug>/<id>.jsonl`` (root = a fake ``~/.claude/projects``)."""
    slug = cwd.replace("/", "-")
    path = Path(root) / slug / f"{session_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(r, ensure_ascii=False) for r in to_claude_records(script, cwd, session_id)]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def render_transcript(script: dict[str, Any], max_out: int = 600) -> str:
    """Plain-text transcript fed to the summariser of the *llm-summary* condition."""
    lines: list[str] = []
    for step in script["steps"]:
        kind = _kind(step)
        if kind == "user":
            lines.append(f"USER: {step['user']}")
        elif kind == "assistant":
            lines.append(f"ASSISTANT: {step['assistant']}")
        elif kind == "limit":
            lines.append(f"[session ended: {step['limit']}]")
        elif kind == "bash":
            lines.append(
                f"ASSISTANT ran `{step['bash']}` (exit {step.get('exit', 0)}):\n{step.get('out', '')[:max_out]}"
            )
        elif kind == "read":
            lines.append(f"ASSISTANT read {step['read']}:\n{step.get('out', '')[:max_out]}")
        elif kind == "edit":
            lines.append(
                f"ASSISTANT edited {step['edit']}: replaced\n{step['old']}\nwith\n{step['new']}"
            )
        else:
            lines.append(f"ASSISTANT wrote {step['write']}")
    return "\n\n".join(lines)
