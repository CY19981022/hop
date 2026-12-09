"""Unit tests for the four Hop MCP tools (fake adapters, temp repos). Module G."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

import hop.mcp.tools as tools
from hop.adapters.base import SessionNotFound
from hop.model import LimitEvent, Message, Session, SessionRef

AWS = "AKIAIOSFODNN7EXAMPLE"  # well-known documentation example key


class FakeAdapter:
    implemented = True

    def __init__(self, name: str, sessions: dict[str, Session] | None = None, stub=False):
        self.name = name
        self.display_name = name.title()
        self.sessions = sessions or {}
        self.stub = stub
        self.listed_with: list = []

    def list_sessions(self, cwd=None):
        self.listed_with.append(cwd)
        if self.stub:
            raise NotImplementedError(f"{self.name} stub")
        refs = [
            SessionRef(self.name, s.session_id, s.cwd, s.updated_at, s.title)
            for s in self.sessions.values()
        ]
        return sorted(refs, key=lambda r: r.updated_at or "", reverse=True)

    def load(self, session_id):
        if self.stub:
            raise NotImplementedError(f"{self.name} stub")
        try:
            return self.sessions[session_id]
        except KeyError:
            raise SessionNotFound(session_id) from None


def make_session(agent="claude", sid="s1", cwd="/x", *, with_limit=False, recovered=False):
    msgs = [
        Message(
            "user", "Add a todo parser and fix the failing test", timestamp="2026-12-01T10:00:00Z"
        ),
        Message("assistant", f"working on it, key {AWS}", timestamp="2026-12-01T10:01:00Z"),
    ]
    s = Session(
        agent=agent, session_id=sid, cwd=cwd, updated_at="2026-12-01T10:05:00Z", messages=msgs
    )
    if with_limit:
        s.limit_events.append(
            LimitEvent(
                agent,
                "You've hit your session limit",
                "five_hour",
                "2026-12-01T15:00:00Z",
                "2026-12-01T10:05:00Z",
            )
        )
        s.messages.append(
            Message("assistant", "limit", kind="limit", timestamp="2026-12-01T10:05:00Z")
        )
    if recovered:
        s.messages.append(Message("assistant", "back again", timestamp="2026-12-01T16:00:00Z"))
    return s


@pytest.fixture
def adapters(monkeypatch):
    reg = {
        "claude": FakeAdapter("claude", {"s1": make_session()}),
        "codex": FakeAdapter("codex", stub=True),
        "gemini": FakeAdapter("gemini"),
        "opencode": FakeAdapter("opencode"),
    }
    monkeypatch.setattr(tools, "get_adapter", lambda name, root=None: reg[name])
    monkeypatch.setattr(tools, "adapter_names", lambda: list(reg))
    return reg


# --------------------------------------------------------------------------- hop_pack


def test_pack_repo_only(repo):
    r = tools.call_tool("hop_pack", {"cwd": str(repo), "target": "gemini"})
    assert not r.is_error
    md, js = Path(r.data["markdown_path"]), Path(r.data["json_path"])
    assert md.parent == repo / ".hop" and md.suffix == ".md" and js.suffix == ".json"
    pack = json.loads(js.read_text())
    assert pack["target_agent"] == "gemini" and pack["source_agent"] is None
    assert "branch main" in r.text and "Wrote handoff pack" in r.text
    assert "hop resume --pack" in r.text and str(js) in r.text
    assert (repo / ".hop" / ".gitignore").read_text().strip() == "*"


def test_pack_with_session_redacts_secrets(repo, adapters):
    adapters["claude"].sessions["s1"].cwd = str(repo)
    r = tools.call_tool(
        "hop_pack",
        {"cwd": str(repo), "from_agent": "claude", "target": "codex", "include_markdown": True},
    )
    assert not r.is_error, r.text
    assert r.data["source_agent"] == "claude" and r.data["session_id"] == "s1"
    assert r.data["redactions"]["count"] >= 1
    md = Path(r.data["markdown_path"]).read_text()
    js = Path(r.data["json_path"]).read_text()
    assert "Add a todo parser" in md
    assert AWS not in md and AWS not in js and AWS not in r.text
    assert "[REDACTED:aws-access-key]" in md


def test_pack_always_passes_redact_true(repo, monkeypatch):
    seen = {}
    real = tools.hop_pack.build_pack

    def spy(cwd, session=None, *, target=None, redact=True):
        seen["redact"] = redact
        return real(cwd, session, target=target, redact=redact)

    monkeypatch.setattr(tools.hop_pack, "build_pack", spy)
    assert not tools.call_tool("hop_pack", {"cwd": str(repo)}).is_error
    assert seen["redact"] is True


def test_pack_errors(repo, adapters, tmp_path):
    r = tools.call_tool("hop_pack", {"cwd": str(tmp_path / "missing")})
    assert r.is_error and "not a directory" in r.text
    r = tools.call_tool("hop_pack", {"cwd": str(repo), "session_id": "s1"})
    assert r.is_error and "from_agent" in r.text
    r = tools.call_tool(
        "hop_pack", {"cwd": str(repo), "from_agent": "claude", "session_id": "nope"}
    )
    assert r.is_error
    r = tools.call_tool("hop_pack", {"cwd": str(repo), "from_agent": "codex"})  # stub adapter
    assert r.is_error and "not implemented" in r.text
    r = tools.call_tool("hop_pack", {"cwd": str(repo), "from_agent": "gemini"})  # no sessions
    assert r.is_error and "no Gemini sessions" in r.text
    assert not (repo / ".hop").exists()


def test_pack_outside_git_repo_still_works(tmp_path):
    r = tools.call_tool("hop_pack", {"cwd": str(tmp_path)})
    assert not r.is_error and "not a git repository" in r.text


# --------------------------------------------------------------------------- hop_list_sessions


def test_list_sessions_all_agents(adapters, tmp_path):
    r = tools.call_tool("hop_list_sessions", {"cwd": str(tmp_path)})
    assert not r.is_error
    groups = {g["agent"]: g for g in r.data["agents"]}
    assert groups["claude"]["sessions"][0]["session_id"] == "s1"
    assert groups["codex"]["note"] == "adapter not implemented yet"
    assert groups["gemini"]["sessions"] == []
    assert "(adapter not implemented yet)" in r.text and "(no sessions)" in r.text
    assert adapters["claude"].listed_with == [tmp_path.resolve()]


def test_list_sessions_one_agent_limit_and_isolation(adapters, monkeypatch):
    adapters["claude"].sessions = {f"s{i}": make_session(sid=f"s{i}", cwd="/x") for i in range(5)}
    r = tools.call_tool("hop_list_sessions", {"agent": "claude", "limit": 2})
    assert len(r.data["agents"]) == 1 and len(r.data["agents"][0]["sessions"]) == 2

    def boom(cwd=None):
        raise RuntimeError("corrupt store")

    monkeypatch.setattr(adapters["gemini"], "list_sessions", boom)
    r = tools.call_tool("hop_list_sessions", {})
    notes = {g["agent"]: g.get("note") for g in r.data["agents"]}
    assert "corrupt store" in notes["gemini"] and notes["claude"] is None


def test_list_sessions_argument_validation(adapters):
    assert tools.call_tool("hop_list_sessions", {"limit": 0}).is_error
    assert tools.call_tool("hop_list_sessions", {"limit": True}).is_error
    assert tools.call_tool("hop_list_sessions", {"agent": "emacs"}).is_error
    assert tools.call_tool("hop_list_sessions", {"bogus": 1}).is_error


# --------------------------------------------------------------------------- hop_read_pack


def test_read_pack_newest_and_formats(repo):
    first = tools.call_tool("hop_pack", {"cwd": str(repo)}).data
    old = Path(first["markdown_path"])
    newer = old.with_name("pack-99999999T999999Z.md")
    newer.write_text("# newer pack\n")
    os.utime(old, (time.time() - 100, time.time() - 100))
    r = tools.call_tool("hop_read_pack", {"cwd": str(repo)})
    assert r.text == "# newer pack\n" and r.data["path"] == str(newer.resolve())
    r = tools.call_tool("hop_read_pack", {"cwd": str(repo), "format": "json"})
    assert json.loads(r.text)["schema_version"]
    r = tools.call_tool("hop_read_pack", {"cwd": str(repo), "path": ".hop/" + old.name})
    assert r.data["path"] == str(old.resolve())


def test_read_pack_truncates(repo):
    hop_dir = repo / ".hop"
    hop_dir.mkdir()
    (hop_dir / "pack-big.md").write_text("x" * 5000)
    r = tools.call_tool("hop_read_pack", {"cwd": str(repo), "max_chars": 1000})
    assert r.data["truncated"] is True and "truncated at 1000" in r.text and len(r.text) < 1200


def test_read_pack_missing(repo):
    r = tools.call_tool("hop_read_pack", {"cwd": str(repo)})
    assert r.is_error and "call hop_pack first" in r.text


def test_read_pack_refuses_arbitrary_files(repo, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("hunter2")
    hop_dir = repo / ".hop"
    hop_dir.mkdir()
    (hop_dir / "notes.md").write_text("not a pack")
    outside = tmp_path / "pack-x.md"  # right name, wrong directory
    outside.write_text("nope")
    (hop_dir / "pack-link.md").symlink_to(secret)  # right place, but resolves elsewhere
    for bad in (
        str(secret),
        "../secret.txt",
        ".hop/notes.md",
        str(outside),
        ".hop/pack-link.md",
        "/etc/passwd",
    ):
        r = tools.call_tool("hop_read_pack", {"cwd": str(repo), "path": bad})
        assert r.is_error, bad
        assert "hunter2" not in r.text and "not a pack" not in r.text


# --------------------------------------------------------------------------- hop_status


def test_status_ok_when_no_limit(adapters, tmp_path):
    r = tools.call_tool("hop_status", {"agent": "claude", "cwd": str(tmp_path)})
    assert not r.is_error and r.data["state"] == "ok" and r.data["session_id"] == "s1"
    assert "no active usage-limit signal" in r.text


def test_status_limit_reached_from_session(adapters, tmp_path):
    adapters["claude"].sessions = {"s1": make_session(with_limit=True)}
    r = tools.call_tool("hop_status", {"agent": "claude", "cwd": str(tmp_path)})
    assert r.data["state"] == "limit_reached"
    assert r.data["limit_event"]["window"] == "five_hour"
    assert "resets 2026-12-01T15:00:00Z" in r.text and "hop_pack" in r.text


def test_status_limit_cleared_after_recovery(adapters, tmp_path):
    adapters["claude"].sessions = {"s1": make_session(with_limit=True, recovered=True)}
    r = tools.call_tool("hop_status", {"agent": "claude", "cwd": str(tmp_path)})
    assert r.data["state"] == "ok"
    assert any("recovered" in n for n in r.data["notes"])


def test_status_text_fallback_on_error_messages(adapters, tmp_path):
    s = make_session()
    s.messages.append(Message("assistant", "RESOURCE_EXHAUSTED: quota exceeded", kind="error"))
    adapters["gemini"].sessions = {"s1": s}
    r = tools.call_tool("hop_status", {"agent": "gemini", "cwd": str(tmp_path)})
    assert r.data["state"] == "limit_reached"


def test_status_recent_text_and_unknown(adapters, tmp_path):
    r = tools.call_tool(
        "hop_status",
        {"agent": "codex", "cwd": str(tmp_path), "recent_text": "You've hit your usage limit."},
    )
    assert r.data["state"] == "limit_reached"  # works even though the codex adapter is a stub
    r = tools.call_tool("hop_status", {"agent": "codex", "cwd": str(tmp_path)})
    assert r.data["state"] == "unknown" and "not implemented" in r.text
    r = tools.call_tool("hop_status", {"agent": "opencode", "cwd": str(tmp_path)})
    assert r.data["state"] == "unknown"  # no sessions
    r = tools.call_tool(
        "hop_status", {"agent": "claude", "cwd": str(tmp_path), "recent_text": "all fine"}
    )
    assert r.data["state"] == "ok"


# --------------------------------------------------------------------------- validation


def test_descriptors_and_validation():
    for t in tools.TOOLS.values():
        d = t.descriptor()
        assert d["name"].startswith("hop_") and d["inputSchema"]["type"] == "object"
    assert tools.call_tool("nope", {}).is_error
    assert tools.call_tool("hop_status", {"agent": 3}).is_error
    assert tools.call_tool("hop_read_pack", {"max_chars": 5}).is_error
    assert tools.call_tool("hop_pack", {"include_markdown": "yes"}).is_error
    assert tools.call_tool("hop_pack", {"target": "vim"}).is_error
    out = tools.ToolResult("hi", {"a": 1}).to_mcp()
    assert out == {"content": [{"type": "text", "text": "hi"}], "structuredContent": {"a": 1}}
    assert tools.ToolResult("bad", is_error=True).to_mcp()["isError"] is True


# --------------------------------------------------------------------------- hop_status: near_limit


def usage_session(
    pct,
    *,
    window="five_hour",
    with_limit=False,
    recovered=False,
):
    """Session whose newest usage reading is ``pct`` (Session.usage_percent / usage_window)."""
    s = make_session(with_limit=with_limit)
    s = Session(
        agent=s.agent,
        session_id=s.session_id,
        cwd=s.cwd,
        updated_at=s.updated_at,
        messages=s.messages,
        limit_events=s.limit_events,
        usage_percent=pct,
        usage_window=window,
    )
    if recovered:
        s.messages.append(Message("assistant", "still going", timestamp="2026-12-01T11:00:00Z"))
    return s


def status(cwd, **kw):
    return tools.call_tool("hop_status", {"agent": "claude", "cwd": str(cwd), **kw})


def test_status_near_limit_at_default_threshold(adapters, tmp_path):
    adapters["claude"].sessions = {"s1": usage_session(85.0)}
    r = status(tmp_path)
    assert r.data["state"] == "near_limit"
    assert r.data["used_percent"] == 85.0 and r.data["usage_window"] == "five_hour"
    assert r.data["warn_percent"] == 80.0
    assert "85% used" in r.text and "five_hour" in r.text and "hop_pack" in r.text


def test_status_threshold_is_adjustable(adapters, tmp_path):
    adapters["claude"].sessions = {"s1": usage_session(85.0)}
    assert status(tmp_path, warn_percent=90).data["state"] == "ok"
    assert status(tmp_path, warn_percent=85).data["state"] == "near_limit"  # inclusive
    adapters["claude"].sessions = {"s1": usage_session(50)}
    assert status(tmp_path, warn_percent=0).data["state"] == "near_limit"
    assert status(tmp_path, warn_percent=50.5).data["state"] == "ok"


def test_status_below_threshold_is_ok_and_reports_usage(adapters, tmp_path):
    adapters["claude"].sessions = {"s1": usage_session(42)}
    r = status(tmp_path)
    assert r.data["state"] == "ok" and r.data["used_percent"] == 42.0
    assert "below the warning threshold" in r.text


def test_status_without_usage_reading_keeps_old_behaviour(adapters, tmp_path):
    r = status(tmp_path)
    assert r.data["state"] == "ok" and r.data["used_percent"] is None
    assert any("no usage percentage" in n for n in r.data["notes"])
    adapters["claude"].sessions = {"s1": make_session(with_limit=True)}
    assert status(tmp_path).data["state"] == "limit_reached"


def test_status_limit_event_percent_is_not_a_usage_reading(adapters, tmp_path):
    # LimitEvent only represents hits: a used_percent on it must not feed near_limit / used_percent
    s = make_session()
    s.limit_events.append(
        LimitEvent("claude", "old", "five_hour", None, "2026-12-01T09:00:00Z", used_percent=95.0)
    )
    s.messages.append(Message("assistant", "recovered", timestamp="2026-12-01T10:30:00Z"))
    adapters["claude"].sessions = {"s1": s}
    r = status(tmp_path)
    assert r.data["used_percent"] is None
    assert r.data["state"] == "ok"


def test_status_100_percent_usage(adapters, tmp_path):
    adapters["claude"].sessions = {"s1": usage_session(100.0)}
    r = status(tmp_path)
    assert r.data["state"] == "limit_reached" and r.data["used_percent"] == 100.0
    adapters["claude"].sessions = {"s1": usage_session(100.0, with_limit=True, recovered=True)}
    r = status(tmp_path)
    assert r.data["state"] == "ok"
    assert any("recovered" in n for n in r.data["notes"])


def test_status_real_limit_wins_over_usage_reading(adapters, tmp_path):
    adapters["claude"].sessions = {"s1": usage_session(85.0, with_limit=True)}
    r = status(tmp_path)
    assert r.data["state"] == "limit_reached" and r.data["used_percent"] == 85.0


def test_status_session_usage_is_clamped_by_model(adapters, tmp_path):
    s = Session("claude", "s1", usage_percent=140, usage_window="weekly")
    assert s.usage_percent == 100.0
    adapters["claude"].sessions = {"s1": s}
    r = status(tmp_path)
    assert r.data["used_percent"] == 100.0 and r.data["state"] == "limit_reached"
    for bad in (-1, True, "90", float("nan")):
        s = Session("claude", "s1", usage_percent=bad)
        assert s.usage_percent is None
        adapters["claude"].sessions = {"s1": s}
        r = status(tmp_path)
        assert r.data["used_percent"] is None and r.data["state"] == "ok"


def test_status_recent_text_still_reports_usage(adapters, tmp_path):
    adapters["claude"].sessions = {"s1": usage_session(85.0)}
    r = status(tmp_path, recent_text="You've hit your session limit")
    assert r.data["state"] == "limit_reached"
    assert r.data["used_percent"] == 85.0 and r.data["usage_window"] == "five_hour"


def test_status_warn_percent_validation(adapters, tmp_path):
    for bad in (-1, 101, "80", True):
        assert status(tmp_path, warn_percent=bad).is_error


# --------------------------------------------------------------------------- hop_status: usage_at timing


def timed_session(
    *,
    pct=None,
    usage_at=None,
    limit_at=None,
    assistant_after=(),
):
    """Everything is passed at construction time."""
    msgs = [Message("user", "do it", timestamp="2026-12-01T09:00:00Z")]
    msgs += [Message("assistant", "ok", timestamp=t) for t in assistant_after]
    events = []
    if limit_at is not None:
        events.append(
            LimitEvent("claude", "You've hit your session limit", "five_hour", None, limit_at)
        )
    return Session(
        agent="claude",
        session_id="s1",
        messages=msgs,
        limit_events=events,
        usage_percent=pct,
        usage_window="five_hour" if pct is not None else None,
        usage_at=usage_at,
    )


def run_status(adapters, tmp_path, session, **kw):
    adapters["claude"].sessions = {"s1": session}
    return status(tmp_path, **kw)


def test_reading_after_limit_and_below_100_means_recovered(adapters, tmp_path):
    s = timed_session(pct=40.0, usage_at="2026-12-01T12:00:00Z", limit_at="2026-12-01T10:00:00Z")
    r = run_status(adapters, tmp_path, s)
    assert r.data["state"] == "ok"
    assert r.data["usage_at"] == "2026-12-01T12:00:00Z"
    assert any("recovered" in n for n in r.data["notes"])


def test_reading_after_limit_but_100_is_limit_reached(adapters, tmp_path):
    s = timed_session(pct=100.0, usage_at="2026-12-01T12:00:00Z", limit_at="2026-12-01T10:00:00Z")
    assert run_status(adapters, tmp_path, s).data["state"] == "limit_reached"


def test_reading_before_limit_event_gives_event_priority(adapters, tmp_path):
    # low reading, but the limit event is newer -> the event decides
    s = timed_session(pct=30.0, usage_at="2026-12-01T09:30:00Z", limit_at="2026-12-01T10:00:00Z")
    assert run_status(adapters, tmp_path, s).data["state"] == "limit_reached"
    # high (>= warn) reading older than the event: still the event
    s = timed_session(pct=95.0, usage_at="2026-12-01T09:30:00Z", limit_at="2026-12-01T10:00:00Z")
    assert run_status(adapters, tmp_path, s).data["state"] == "limit_reached"


def test_reading_before_event_that_was_cleared_by_assistant_is_not_near_limit(adapters, tmp_path):
    s = timed_session(
        pct=95.0,
        usage_at="2026-12-01T09:30:00Z",
        limit_at="2026-12-01T10:00:00Z",
        assistant_after=("2026-12-01T11:00:00Z",),
    )
    r = run_status(adapters, tmp_path, s)
    assert r.data["state"] == "ok"


def test_100_reading_vs_later_recovery_evidence(adapters, tmp_path):
    # limit 10:00, recovery (assistant) 11:00, 100% reading 10:30 -> recovery is newer -> ok
    s = timed_session(
        pct=100.0,
        usage_at="2026-12-01T10:30:00Z",
        limit_at="2026-12-01T10:00:00Z",
        assistant_after=("2026-12-01T11:00:00Z",),
    )
    assert run_status(adapters, tmp_path, s).data["state"] == "ok"
    # 100% reading at the same time as / after the recovery evidence -> limit_reached
    s = timed_session(
        pct=100.0,
        usage_at="2026-12-01T11:00:00Z",
        limit_at="2026-12-01T10:00:00Z",
        assistant_after=("2026-12-01T10:30:00Z",),
    )
    assert run_status(adapters, tmp_path, s).data["state"] == "limit_reached"


def test_100_reading_without_limit_event_is_limit_reached(adapters, tmp_path):
    s = timed_session(pct=100.0, usage_at="2026-12-01T10:30:00Z")
    assert run_status(adapters, tmp_path, s).data["state"] == "limit_reached"
    s = timed_session(pct=100.0)  # no usage_at either
    assert run_status(adapters, tmp_path, s).data["state"] == "limit_reached"


def test_missing_usage_at_falls_back_to_message_logic(adapters, tmp_path):
    # limit + later assistant message => recovered; 100% reading has no time -> approximation: ok
    s = timed_session(
        pct=100.0, limit_at="2026-12-01T10:00:00Z", assistant_after=("2026-12-01T11:00:00Z",)
    )
    assert run_status(adapters, tmp_path, s).data["state"] == "ok"
    # limit still active (no recovery) -> limit_reached
    s = timed_session(pct=100.0, limit_at="2026-12-01T10:00:00Z")
    assert run_status(adapters, tmp_path, s).data["state"] == "limit_reached"
    # low reading without usage_at cannot clear an active limit
    s = timed_session(pct=20.0, limit_at="2026-12-01T10:00:00Z")
    assert run_status(adapters, tmp_path, s).data["state"] == "limit_reached"


def test_mixed_timezones_are_compared_as_utc(adapters, tmp_path):
    # 12:00+08:00 == 04:00Z, limit at 05:00Z is later -> event wins
    s = timed_session(
        pct=30.0, usage_at="2026-12-01T12:00:00+08:00", limit_at="2026-12-01T05:00:00Z"
    )
    assert run_status(adapters, tmp_path, s).data["state"] == "limit_reached"
    # 14:00+08:00 == 06:00Z, later than the 05:00Z limit and < 100 -> recovered
    s = timed_session(
        pct=30.0, usage_at="2026-12-01T14:00:00+08:00", limit_at="2026-12-01T05:00:00Z"
    )
    assert run_status(adapters, tmp_path, s).data["state"] == "ok"
    # naive timestamps are read as UTC (contract: RFC 3339, UTC where the source allows)
    s = timed_session(pct=30.0, usage_at="2026-12-01T06:00:00", limit_at="2026-12-01T05:00:00Z")
    assert run_status(adapters, tmp_path, s).data["state"] == "ok"
    s = timed_session(
        pct=30.0, usage_at="2026-12-01T04:00:00", limit_at="2026-12-01T05:00:00+00:00"
    )
    assert run_status(adapters, tmp_path, s).data["state"] == "limit_reached"


def test_unparseable_usage_at_is_treated_as_missing(adapters, tmp_path):
    s = timed_session(pct=30.0, usage_at="not a time", limit_at="2026-12-01T05:00:00Z")
    r = run_status(adapters, tmp_path, s)
    assert r.data["state"] == "limit_reached"  # cannot place the reading: event stays in force
    assert r.data["usage_at"] == "not a time"


def test_offsets_differ_between_reading_limit_and_messages(adapters, tmp_path):
    # limit 18:00+08:00 == 10:00Z; reading 10:30Z is later and < 100 -> recovered
    s = timed_session(
        pct=30.0, usage_at="2026-12-01T10:30:00Z", limit_at="2026-12-01T18:00:00+08:00"
    )
    assert run_status(adapters, tmp_path, s).data["state"] == "ok"
    # reading 17:30+08:00 == 09:30Z is earlier than the 10:00Z limit -> event wins
    s = timed_session(
        pct=30.0, usage_at="2026-12-01T17:30:00+08:00", limit_at="2026-12-01T10:00:00Z"
    )
    assert run_status(adapters, tmp_path, s).data["state"] == "limit_reached"
    # assistant recovery 19:00+08:00 == 11:00Z, 100% reading 10:30Z is earlier -> ok
    s = timed_session(
        pct=100.0,
        usage_at="2026-12-01T10:30:00Z",
        limit_at="2026-12-01T18:00:00+08:00",
        assistant_after=("2026-12-01T19:00:00+08:00",),
    )
    assert run_status(adapters, tmp_path, s).data["state"] == "ok"
    # same recovery, but the 100% reading is 19:30+08:00 == 11:30Z, later -> limit_reached
    s = timed_session(
        pct=100.0,
        usage_at="2026-12-01T19:30:00+08:00",
        limit_at="2026-12-01T10:00:00Z",
        assistant_after=("2026-12-01T11:00:00Z",),
    )
    assert run_status(adapters, tmp_path, s).data["state"] == "limit_reached"


def test_parse_ts_normalises_to_utc():
    a = tools._parse_ts("2026-12-01T18:00:00+08:00")
    b = tools._parse_ts("2026-12-01T10:00:00Z")
    c = tools._parse_ts("2026-12-01T10:00:00")
    assert a == b == c and a.utcoffset().total_seconds() == 0
    assert tools._parse_ts("garbage") is None and tools._parse_ts(None) is None


@pytest.mark.parametrize("force", [False, True])
def test_pack_with_explicit_session_from_another_project(repo, adapters, force):
    other = repo.parent / (repo.name + "-unrelated")
    other.mkdir()
    adapters["claude"].sessions["s1"].cwd = str(other)
    args = {"cwd": str(repo), "from_agent": "claude", "session_id": "s1"}
    if force:
        args["force"] = True
    result = tools.call_tool("hop_pack", args)
    assert result.is_error is not force
    assert bool(list((repo / ".hop").glob("pack-*.json"))) is force
    assert str(other) in result.text
    if force:
        assert "warning" in result.text and "force" in result.text
