"""Fixture sanity: every fixture parses, tells the same story, and contains the redaction bait.

These guard the fixtures themselves (so adapter owners can trust them); adapter-specific
assertions belong in tests/test_adapter_<agent>.py.
"""

import json
import sqlite3
import sys

import pytest

BAIT = "AKIAIOSFODNN7EXAMPLE"


def _jsonl(p):
    return [json.loads(line) for line in p.read_text().splitlines() if line.strip()]


def test_claude_fixture(fixtures):
    files = sorted((fixtures / "claude" / "home").rglob("*.jsonl"))
    assert files  # adapters may add more fixtures; the base one is checked here
    f = next(x for x in files if x.stem == "3f2a9c1e-7b64-4d0a-9a51-0c1d2e3f4a5b")
    rows = _jsonl(f)
    assert {r["sessionId"] for r in rows if "sessionId" in r} == {f.stem}
    assert f.parent.name == "-home-dev-acme-todo"  # cwd with '/' -> '-'
    limit = [r for r in rows if r.get("apiError") == "usage_limit_reached"]
    assert limit and limit[0]["quotaLimits"]["rateLimitType"] == "five_hour"
    assert BAIT in f.read_text()


def test_codex_fixture(fixtures):
    files = sorted((fixtures / "codex" / "home").rglob("rollout-*.jsonl"))
    assert files  # adapters may add more rollout fixtures; the base one is checked here
    f = next(x for x in files if x.name.endswith("0198f3a2-5d1e-7c4b-b6a0-2e9f8d7c6b5a.jsonl"))
    rows = _jsonl(f)
    assert rows[0]["type"] == "session_meta" and rows[0]["payload"]["id"] in f.name
    types = {r["type"] for r in rows}
    assert {"session_meta", "turn_context", "response_item", "event_msg"} <= types
    assert any(r["payload"].get("type") == "custom_tool_call" for r in rows)
    assert BAIT in f.read_text()


def test_gemini_fixtures(fixtures):
    import hashlib

    chats = list((fixtures / "gemini").rglob("chats/session-*"))
    assert {c.suffix for c in chats} == {".json", ".jsonl"}
    h = hashlib.sha256(b"/home/dev/acme-todo").hexdigest()
    legacy = next(c for c in chats if c.suffix == ".json")
    d = json.loads(legacy.read_text())
    assert d["projectHash"] == h and legacy.parent.parent.name == h
    assert {m["type"] for m in d["messages"]} == {"user", "gemini", "error"}
    assert BAIT in legacy.read_text()
    modern = _jsonl(next(c for c in chats if c.suffix == ".jsonl"))
    assert modern[0]["projectHash"] == h
    assert any("$rewindTo" in r for r in modern) and any("$patch" in r for r in modern)


def test_opencode_fixture(fixtures, tmp_path):
    sys.path.insert(0, str(fixtures / "opencode"))
    try:
        from build_db import build_db
    finally:
        sys.path.pop(0)
    db = build_db(tmp_path)
    con = sqlite3.connect(db)
    assert con.execute("select directory, title from session").fetchone() == (
        "/home/dev/acme-todo",
        "Fix due-date timezone parsing",
    )
    assert con.execute("select count(*) from message").fetchone()[0] == 4
    blobs = " ".join(r[0] for r in con.execute("select data from part"))
    assert BAIT in blobs
    err = [json.loads(r[0]) for r in con.execute("select data from message")][-1]
    assert err["error"]["data"]["statusCode"] == 429


@pytest.mark.parametrize("agent", ["claude", "codex", "gemini", "opencode"])
def test_every_agent_has_fixture(fixtures, agent):
    assert any((fixtures / agent / "home").rglob("*.json*"))


def test_opencode_real_capture(fixtures):
    d = json.loads((fixtures / "opencode" / "real_capture_1.19.6.json").read_text())
    (ses,) = d["session"]
    assert ses["version"] == "1.19.6" and ses["project_id"] == "global"
    assert [m["data"]["role"] for m in d["message"]] == ["user", "assistant"]
    assert {p["data"]["type"] for p in d["part"]} == {"text", "step-start", "step-finish"}
