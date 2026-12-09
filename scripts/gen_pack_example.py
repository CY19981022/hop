#!/usr/bin/env python3
"""Regenerate the sample handoff pack in ``docs/examples/``. OWNER: module E.

Reproduce (from the repository root, needs ``git`` on PATH)::

    python scripts/gen_pack_example.py            # writes docs/examples/handoff-pack.example.{md,json}
    python scripts/gen_pack_example.py --out DIR  # writes the two files into DIR instead
    python scripts/gen_pack_example.py --check    # exit 1 if docs/examples is out of date

The output is **byte-for-byte deterministic**: every timestamp is fixed (git author/committer
dates, pack ``created_at``), the git identity is fixed, git runs with the user's global/system
config disabled, and the repository is built in a throw-away temp directory. The scenario is the
shared synthetic one from ``tests/fixtures/claude`` (pytest 1 failed / 14 passed, edit of
``todo/parser.py``, leaked env values, usage limit), turned into a ``Session`` by a minimal
stand-in for the Claude adapter - only for producing the example.
``tests/test_pack_example.py`` regenerates into a temp dir and compares with the committed files.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))  # run from a checkout without installing

import hop  # noqa: E402
from hop.model import FileTouch, LimitEvent, Message, Session, ToolCall  # noqa: E402
from hop.pack import build_pack, render_markdown  # noqa: E402

FIXTURE_ROOT = REPO_ROOT / "tests" / "fixtures"
EXAMPLE_DIR = REPO_ROOT / "docs" / "examples"
MD_NAME = "handoff-pack.example.md"
JSON_NAME = "handoff-pack.example.json"

FIXED_CREATED_AT = "2026-12-08T09:30:00+00:00"  # pack creation time shown in the example
FIXED_GIT_DATE = "2026-12-07T09:14:20+08:00"  # author/committer date of the example commit
DISPLAY_CWD = "/home/dev/acme-todo"
GIT_IDENTITY = {"GIT_AUTHOR_NAME": "T", "GIT_COMMITTER_NAME": "T"}


def _git(cwd: Path, *args: str) -> None:
    env = {
        **os.environ,
        **GIT_IDENTITY,
        "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_EMAIL": "t@example.invalid",
        "GIT_AUTHOR_DATE": FIXED_GIT_DATE,
        "GIT_COMMITTER_DATE": FIXED_GIT_DATE,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "LC_ALL": "C",
    }
    subprocess.run(
        ["git", "-c", "commit.gpgsign=false", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        env=env,
    )


def build_repo(root: Path) -> Path:
    """Create the tiny example repository: one commit, one stash, one modified file, two untracked files."""
    repo = root / "acme-todo"
    (repo / "todo").mkdir(parents=True)
    (repo / "tests").mkdir()
    _git(repo, "init", "-q", "-b", "fix/due-date-tz")
    (repo / "todo/parser.py").write_text(
        "from datetime import datetime\n\n\ndef parse_due_date(s):\n"
        "    return datetime.strptime(s, '%Y-%m-%dT%H:%M:%S')\n",
        encoding="utf-8",
    )
    (repo / "tests/test_parser.py").write_text(
        "from todo.parser import parse_due_date\n\n\ndef test_parse_due_date():\n"
        "    assert parse_due_date('2026-12-07T09:00:00+08:00').utcoffset() is not None\n",
        encoding="utf-8",
    )
    (repo / "pyproject.toml").write_text(
        "[tool.pytest.ini_options]\ntestpaths=['tests']\n", encoding="utf-8"
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "parser: parse naive ISO timestamps")
    # an earlier experiment parked in a stash (shows up under "### Stashes")
    (repo / "todo/parser.py").write_text(
        "from datetime import datetime\n\n\ndef parse_due_date(s):\n"
        "    return datetime.strptime(s, '%Y-%m-%dT%H:%M:%S%z')\n",
        encoding="utf-8",
    )
    _git(repo, "stash", "push", "-q", "-m", "experiment: strptime with %z")
    (repo / "todo/parser.py").write_text(
        "from datetime import datetime, timezone\n\n\ndef parse_due_date(s):\n"
        "    return datetime.fromisoformat(s)\n",
        encoding="utf-8",
    )
    (repo / ".env").write_text("DATABASE_" + "PASSWORD=hunter2" + "hunter2\n", encoding="utf-8")
    (repo / "scratch.txt").write_text("notes\n", encoding="utf-8")
    return repo


def _call(name: str, result: str | None = None, **args: object) -> ToolCall:
    exit_code = args.pop("exit_code", None)
    return ToolCall(
        id=str(args.pop("id", "")),
        name=name,
        arguments=dict(args),
        result=result,
        exit_code=exit_code if isinstance(exit_code, int) else None,
    )


def session_from_fixture(fixtures: Path = FIXTURE_ROOT) -> Session:
    """Minimal stand-in for the Claude adapter: fixture JSONL -> Session."""
    (path,) = (fixtures / "claude" / "home").rglob("*.jsonl")
    s = Session(agent="claude", session_id=path.stem, cwd=DISPLAY_CWD)
    pending: dict[str, ToolCall] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        rec = json.loads(line)
        m = rec.get("message")
        if not m or rec.get("type") not in ("user", "assistant"):
            continue
        content = m["content"]
        if isinstance(content, str):
            s.messages.append(Message(role=m["role"], text=content))
            continue
        text: list[str] = []
        calls: list[ToolCall] = []
        for b in content:
            if b["type"] == "text":
                text.append(b["text"])
            elif b["type"] == "tool_use":
                tc = ToolCall(id=b["id"], name=b["name"], arguments=dict(b["input"]))
                pending[b["id"]] = tc
                calls.append(tc)
                if b["name"] in ("Edit", "Write") and "file_path" in b["input"]:
                    s.files_touched.append(FileTouch("todo/parser.py", "edit"))
            elif b["type"] == "tool_result":
                pending[b["tool_use_id"]].result = str(b["content"])
        if text or calls:
            s.messages.append(Message(role=m["role"], text="\n".join(text), tool_calls=calls))
    return s


def build_example_session() -> Session:
    """The fixture session plus a few synthetic turns that exercise every facts section."""
    s = session_from_fixture()
    extra = [
        Message(
            role="assistant",
            text="Plan so far.",
            tool_calls=[
                _call(
                    "TodoWrite",
                    todos=[
                        {
                            "content": "Normalise parsed datetimes to UTC in parse_due_date",
                            "status": "in_progress",
                        },
                        {"content": "Add a regression test for naive input", "status": "pending"},
                        {"content": "Run the full test suite", "status": "pending"},
                    ],
                )
            ],
        ),
        Message(
            role="assistant", text="Should naive timestamps be treated as UTC or as local time?"
        ),
        Message(
            role="assistant",
            text=(
                "Tried patching strptime with a custom format but that didn't work because %z "
                "cannot parse the +08:00 colon on Python 3.10."
            ),
            tool_calls=[
                _call(
                    "Bash",
                    "todo/parser.py:5: error: Incompatible return value type",
                    command="python -m mypy todo/",
                    exit_code=1,
                )
            ],
        ),
        Message(
            role="user",
            text="Also keep naive timestamps working, and leave tests/test_parser.py alone.",
        ),
        Message(
            role="assistant",
            text=(
                "FYI the CI env dump showed DATABASE_"
                + "PASSWORD=hunter2"
                + "hunter2 and AKIA"
                + "IOSFODNN7EXAMPLE, so do not paste env output anywhere."
            ),
        ),
    ]
    at = max(len(s.messages) - 1, 0)  # insert all just before the final (limit) message
    s.messages[at:at] = extra
    s.limit_events = [
        LimitEvent(
            "claude", "You've hit your session limit · resets 5:20pm (Asia/Shanghai)", "five_hour"
        )
    ]
    return s


def generate() -> tuple[str, str]:
    """Return ``(markdown, json_text)`` of the example pack. Deterministic."""
    with tempfile.TemporaryDirectory(prefix="hop-example-") as tmp:
        repo = build_repo(Path(tmp))
        pack = build_pack(repo, build_example_session(), target="codex")
    pack.created_at = FIXED_CREATED_AT
    pack.cwd = DISPLAY_CWD
    pack.git.root = DISPLAY_CWD
    md = render_markdown(pack)
    js = json.dumps(pack.to_dict(), indent=2, ensure_ascii=False) + "\n"
    return md, js


def main(argv: list[str] | None = None) -> int:
    # Isolate from the caller's environment: the user's global/system git config (diff.context,
    # core.autocrlf, diff.noprefix, color.ui ...) and locale must not change the example.
    os.environ["GIT_CONFIG_GLOBAL"] = os.devnull
    os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
    os.environ["LC_ALL"] = "C"
    ap = argparse.ArgumentParser(description="regenerate docs/examples/handoff-pack.example.*")
    ap.add_argument("--out", type=Path, default=EXAMPLE_DIR, help="output directory")
    ap.add_argument(
        "--check", action="store_true", help="do not write; fail if the committed example differs"
    )
    args = ap.parse_args(argv)
    md, js = generate()
    if args.check:
        stale = [
            n
            for n, content in ((MD_NAME, md), (JSON_NAME, js))
            if not (args.out / n).is_file() or (args.out / n).read_text(encoding="utf-8") != content
        ]
        if stale:
            print(f"out of date: {', '.join(stale)} (run: python scripts/gen_pack_example.py)")
            return 1
        print("docs/examples is up to date")
        return 0
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / MD_NAME).write_text(md, encoding="utf-8")
    (args.out / JSON_NAME).write_text(js, encoding="utf-8")
    print(f"wrote {args.out / MD_NAME}\nwrote {args.out / JSON_NAME}  (hop {hop.__version__})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
