"""Helpers shared by the pack tests (module E). Contains no tests.

Everything here is synthetic. Secret-looking strings are assembled at runtime so no scannable
token literal is stored in the repo (``AKIAIOSFODNN7EXAMPLE`` is AWS's documented example key).
"""

from __future__ import annotations

import json
import random
import string
import subprocess
from pathlib import Path

from hop.model import FileTouch, Message, Session, ToolCall

GH = "ghp_" + "A1b2C3d4" * 5
SK = "sk-" + "Zy9x8W7v" * 5
PW = "hunter2hunter2"


def random_key(n: int = 40, seed: int = 7) -> str:
    """Deterministic base62 string that looks like an unknown provider's API key."""
    rnd = random.Random(seed)
    alphabet = string.ascii_letters + string.digits
    while True:
        s = "".join(rnd.choice(alphabet) for _ in range(n))
        if (
            any(c.isdigit() for c in s)
            and any(c.isupper() for c in s)
            and any(c.islower() for c in s)
        ):
            return s


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def msg(role: str, text: str, **kw) -> Message:
    return Message(role=role, text=text, **kw)  # type: ignore[arg-type]


def call(name: str, result: str | None = None, **args) -> ToolCall:
    exit_code = args.pop("exit_code", None)
    is_error = args.pop("is_error", False)
    return ToolCall(
        id=f"t{abs(hash((name, str(args)))) % 10_000}",
        name=name,
        arguments=args,
        result=result,
        exit_code=exit_code,
        is_error=is_error,
    )


def session_from_claude_fixture(fixtures: Path, cwd: str | None = None) -> Session:
    """Minimal stand-in for the (not yet merged) Claude adapter: fixture JSONL -> Session.

    Only used to push the shared synthetic scenario (pytest 1 failed, edit todo/parser.py, leaked
    env, usage limit) through the pack builder; the real adapter lives in module B.
    """
    (path,) = (fixtures / "claude" / "home").rglob("*.jsonl")
    s = Session(agent="claude", session_id=path.stem, cwd=cwd)
    pending: dict[str, ToolCall] = {}
    for line in path.read_text().splitlines():
        rec = json.loads(line)
        m = rec.get("message")
        if not m or rec.get("type") not in ("user", "assistant"):
            continue
        content = m["content"]
        if isinstance(content, str):
            s.messages.append(msg(m["role"], content))
            continue
        text, calls = [], []
        for b in content:
            if b["type"] == "text":
                text.append(b["text"])
            elif b["type"] == "tool_use":
                tc = call(b["name"], **b["input"])
                tc.id = b["id"]
                pending[b["id"]] = tc
                calls.append(tc)
                if "file_path" in b["input"] and b["name"] in ("Edit", "Write"):
                    s.files_touched.append(FileTouch("todo/parser.py", "edit"))
            elif b["type"] == "tool_result":
                pending[b["tool_use_id"]].result = str(b["content"])
        if text or calls:
            s.messages.append(msg(m["role"], "\n".join(text), tool_calls=calls))
    return s
