"""Tests for the Claude Code adapter. OWNER: module B.

Primary fixture: tests/fixtures/claude/home (the shared scenario). Extra synthetic sessions
(fork/rewind, compaction, corrupt lines, legacy format, oversized output) live in
tests/fixtures/claude/extra/<slug>/<id>.jsonl. Tests copy them into a temp projects dir.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from hop.adapters import get_adapter
from hop.adapters.base import SessionNotFound
from hop.adapters.claude import ClaudeAdapter, encode_cwd
from hop.adapters.claude_extract import (
    bash_file_effects,
    is_test_command,
    parse_test_output,
    relativize,
    truncate_text,
)
from hop.adapters.claude_parse import iso_from_epoch, parse_session
from hop.cli import main
from hop.model import Session

HOME_FIX = Path(__file__).parent / "fixtures" / "claude" / "home"
EXTRA_FIX = Path(__file__).parent / "fixtures" / "claude" / "extra"
SCENARIO_ID = "3f2a9c1e-7b64-4d0a-9a51-0c1d2e3f4a5b"
ACME = Path("/home/dev/acme-todo")

FORK = "fork0001-aaaa-4bbb-8ccc-000000000001"
COMPACT = "comp0001-aaaa-4bbb-8ccc-000000000002"
BROKEN = "brok0001-aaaa-4bbb-8ccc-000000000003"
LEGACY = "lega0001-aaaa-4bbb-8ccc-000000000004"
LONG = "long0001-aaaa-4bbb-8ccc-000000000005"
EMPTY = "empt0001-aaaa-4bbb-8ccc-000000000006"


# --------------------------------------------------------------------------- fixtures


@pytest.fixture
def adapter() -> ClaudeAdapter:
    return ClaudeAdapter(root=HOME_FIX)


@pytest.fixture
def store(tmp_path: Path) -> Path:
    """projects dir = shared scenario + every extra fixture."""
    projects = tmp_path / "projects"
    shutil.copytree(HOME_FIX / ".claude" / "projects", projects)
    for f in EXTRA_FIX.rglob("*.jsonl"):
        dest = projects / f.parent.name / f.name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(f, dest)
    return projects


@pytest.fixture
def multi(store: Path) -> ClaudeAdapter:
    return ClaudeAdapter(root=store)


def load(a: ClaudeAdapter, sid: str) -> Session:
    return a.load(sid)


def texts(s: Session, role: str | None = None, kind: str = "message") -> list[str]:
    return [m.text for m in s.messages if m.kind == kind and (role is None or m.role == role)]


def write_jsonl(root: Path, rows: list, slug: str = "-tmp-proj", sid: str = "s1") -> Path:
    d = root / slug
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{sid}.jsonl"
    f.write_text("\n".join(r if isinstance(r, str) else json.dumps(r) for r in rows) + "\n")
    return f


# --------------------------------------------------------------------------- registry / roots


def test_registered_and_implemented():
    ad = get_adapter("claude")
    assert isinstance(ad, ClaudeAdapter) and ad.implemented is True
    assert ad.binary == "claude"


def test_default_root_honours_env(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    assert ClaudeAdapter().root == tmp_path / "cfg" / "projects"
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    monkeypatch.setenv("HOME", str(tmp_path / "h"))
    assert ClaudeAdapter().root == tmp_path / "h" / ".claude" / "projects"


@pytest.mark.parametrize(
    "root",
    [HOME_FIX, HOME_FIX / ".claude", HOME_FIX / ".claude" / "projects"],
    ids=["fake-home", "config-dir", "projects-dir"],
)
def test_root_may_be_home_config_or_projects_dir(root):
    ad = ClaudeAdapter(root=root)
    assert ad.detect() is True
    assert [r.session_id for r in ad.list_sessions()] == [SCENARIO_ID]


def test_detect_missing_store(tmp_path):
    assert ClaudeAdapter(root=tmp_path / "nope").detect() is False


def test_detect_needs_a_session_file(tmp_path):
    """detect(): missing root, empty dir, or a store without any ``*.jsonl`` session -> False."""
    assert ClaudeAdapter(root=tmp_path / "missing").detect() is False
    empty = tmp_path / "empty"
    empty.mkdir()
    assert ClaudeAdapter(root=empty).detect() is False
    # project folders exist but hold no session files
    (empty / "-home-dev-a").mkdir()
    (empty / "-home-dev-b").mkdir()
    (empty / "stray.json").write_text("{}")
    assert ClaudeAdapter(root=empty).detect() is False
    # a fake $HOME whose .claude/projects is empty
    home = tmp_path / "home"
    (home / ".claude" / "projects").mkdir(parents=True)
    assert ClaudeAdapter(root=home).detect() is False
    # one session file (even empty) -> detected
    (empty / "-home-dev-a" / "s.jsonl").write_text("")
    assert ClaudeAdapter(root=empty).detect() is True
    # subagent logs alone are not sessions
    only_sub = tmp_path / "sub"
    (only_sub / "-p" / "sid" / "subagents").mkdir(parents=True)
    (only_sub / "-p" / "sid" / "subagents" / "agent-1.jsonl").write_text("{}\n")
    assert ClaudeAdapter(root=only_sub).detect() is False


def test_env_var_selects_store_end_to_end(monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(HOME_FIX / ".claude"))
    ad = ClaudeAdapter()
    assert ad.detect() and ad.list_sessions(ACME)[0].session_id == SCENARIO_ID


def test_encode_cwd():
    assert encode_cwd("/home/dev/acme-todo") == "-home-dev-acme-todo"
    assert encode_cwd(Path("/home/me/my.proj_x")) == "-home-me-my-proj-x"


# --------------------------------------------------------------------------- shared scenario


def test_scenario_metadata(adapter):
    s = adapter.load(SCENARIO_ID)
    assert (s.agent, s.session_id) == ("claude", SCENARIO_ID)
    assert s.cwd == "/home/dev/acme-todo"
    assert s.git_branch == "fix/due-date-tz"
    assert s.model == "claude-sonnet-4-5"  # never "<synthetic>"
    assert s.agent_version == "2.1.337"
    assert s.title == "Fix due-date timezone parsing"
    assert s.started_at == "2026-12-07T01:14:22.100Z"
    assert s.updated_at == "2026-12-07T01:15:02.000Z"
    assert s.source_path and s.source_path.endswith(f"{SCENARIO_ID}.jsonl")
    assert s.warnings == []


def test_scenario_goal_and_messages(adapter):
    s = adapter.load(SCENARIO_ID)
    first = s.messages[0]
    assert first.role == "user" and first.text.startswith("The test test_parse_due_date")
    assert "todo/parser.py" in first.text
    assert [m.role for m in s.messages].count("user") == 1  # tool results are not user turns
    thinking = [m for m in s.messages if m.kind == "thinking"]
    assert [m.text for m in thinking] == ["I should read the failing test and the parser first."]
    assert s.messages[-1].kind == "limit"


def test_scenario_tool_calls_and_results(adapter):
    s = adapter.load(SCENARIO_ID)
    calls = [c for m in s.messages for c in m.tool_calls]
    assert [c.name for c in calls] == ["Bash", "Read", "Edit", "Bash", "Bash"]
    bash = calls[0]
    assert bash.arguments["command"] == "pytest -x -q"
    assert bash.timestamp == "2026-12-07T01:14:26.000Z"
    assert "1 failed, 14 passed" in (bash.result or "")
    assert bash.exit_code == 0 and bash.is_error is False
    assert "AKIAIOSFODNN7EXAMPLE" in (calls[-1].result or "")  # adapters never redact
    assert all(c.result is not None for c in calls)
    # text and its tool_use lines share one assistant turn (same message.id)
    turn = next(m for m in s.messages if m.tool_calls and m.text.startswith("I'll start"))
    assert [c.id for c in turn.tool_calls] == ["toolu_01"]


def test_scenario_two_pytest_runs(adapter):
    s = adapter.load(SCENARIO_ID)
    assert len(s.test_runs) == 2
    for t in s.test_runs:
        assert t.command == "pytest -x -q"
        assert (t.passed, t.failed) == (14, 1)
        assert t.exit_code == 1  # summary says failures even though the wrapper reported 0
        assert t.summary == "1 failed, 14 passed in 0.41s"
        assert t.source == "session"
        assert "1 failed, 14 passed" in t.output_tail
    assert s.test_runs[0].timestamp < s.test_runs[1].timestamp
    assert "ValueError" in s.test_runs[0].output_tail
    assert "AssertionError" in s.test_runs[1].output_tail


def test_scenario_files_touched(adapter):
    s = adapter.load(SCENARIO_ID)
    got = {(f.path, f.action, f.count) for f in s.files_touched}
    assert got == {("todo/parser.py", "read", 1), ("todo/parser.py", "edit", 1)}


def test_scenario_limit_event(adapter):
    (ev,) = adapter.load(SCENARIO_ID).limit_events
    assert ev.agent == "claude" and ev.window == "five_hour"
    assert ev.resets_at == "2026-12-07T10:40:00Z"  # epoch 1796640000
    assert ev.timestamp == "2026-12-07T01:15:02.000Z"
    assert "session limit" in ev.message and "5:20pm" in ev.message


# --------------------------------------------------------------------------- listing / discovery


def test_list_sessions_newest_first_across_projects(multi):
    refs = multi.list_sessions()
    ids = [r.session_id for r in refs]
    # empty file is listed, but always last (its mtime "now" is newer than every record timestamp)
    assert ids == [SCENARIO_ID, FORK, COMPACT, BROKEN, LEGACY, LONG, EMPTY]
    stamped = [r.updated_at for r in refs if r.session_id != EMPTY]
    assert stamped == sorted(stamped, reverse=True)
    assert all(r.agent == "claude" and r.path and Path(r.path).is_file() for r in refs)


def test_list_session_ref_fields(multi):
    ref = {r.session_id: r for r in multi.list_sessions()}
    assert ref[SCENARIO_ID].cwd == "/home/dev/acme-todo"
    assert ref[SCENARIO_ID].title == "Fix due-date timezone parsing"
    assert ref[SCENARIO_ID].updated_at == "2026-12-07T01:15:02.000Z"
    assert ref[COMPACT].cwd == "/home/dev/other-proj"
    assert ref[COMPACT].title == "Set up the build for other-proj."  # first prompt fallback
    assert ref[BROKEN].title == "/init --force"
    assert ref[LONG].title and len(ref[LONG].title) <= 80


def test_list_filters_by_cwd(multi):
    acme = [r.session_id for r in multi.list_sessions(ACME)]
    assert acme == [SCENARIO_ID, FORK, BROKEN, LONG]  # empty file has no record: no slug fallback
    assert [r.session_id for r in multi.list_sessions(Path("/home/dev/other-proj"))] == [COMPACT]
    assert [r.session_id for r in multi.list_sessions(Path("/home/dev/legacy-proj/"))] == [LEGACY]
    assert multi.list_sessions(Path("/home/dev/nothing")) == []
    # a parent / sub directory is not "the same cwd"
    assert multi.list_sessions(Path("/home/dev")) == []
    assert multi.list_sessions(Path("/home/dev/acme-todo/todo")) == []


def test_cwd_filter_uses_record_field_not_slug(tmp_path):
    # slug says "-x-y" but the real cwd (with a literal dash) is /x-y
    write_jsonl(
        tmp_path,
        [{"type": "user", "uuid": "u", "cwd": "/x-y", "message": {"content": "hi"}}],
        slug="-x-y",
        sid="a",
    )
    write_jsonl(
        tmp_path,
        [{"type": "user", "uuid": "u", "cwd": "/x/y", "message": {"content": "hi"}}],
        slug="-x-y",
        sid="b",
    )
    ad = ClaudeAdapter(root=tmp_path)
    assert [r.session_id for r in ad.list_sessions(Path("/x-y"))] == ["a"]
    assert [r.session_id for r in ad.list_sessions(Path("/x/y"))] == ["b"]


def test_cwd_filter_falls_back_to_slug_when_no_cwd_field(tmp_path):
    write_jsonl(
        tmp_path,
        [{"type": "summary", "summary": "s", "leafUuid": "z"}],
        slug="-home-dev-p",
        sid="a",
    )
    ad = ClaudeAdapter(root=tmp_path)
    assert [r.session_id for r in ad.list_sessions(Path("/home/dev/p"))] == ["a"]
    assert ad.list_sessions(Path("/home/dev/q")) == []


def test_cwd_filter_follows_symlinks(multi, tmp_path):
    link = tmp_path / "link"
    link.symlink_to(tmp_path)  # unrelated: resolves to tmp_path, must not match anything
    assert multi.list_sessions(link) == []


def test_subagent_logs_are_not_sessions(store):
    sub = store / "-home-dev-acme-todo" / SCENARIO_ID / "subagents"
    sub.mkdir(parents=True)
    (sub / "agent-abc.jsonl").write_text(
        json.dumps(
            {
                "type": "user",
                "uuid": "z",
                "isSidechain": True,
                "cwd": "/home/dev/acme-todo",
                "message": {"content": "sub"},
            }
        )
        + "\n"
    )
    ids = [r.session_id for r in ClaudeAdapter(root=store).list_sessions()]
    assert "agent-abc" not in ids and len(ids) == 7


def test_ordering_falls_back_to_mtime_without_timestamps(tmp_path):
    import os

    a = write_jsonl(
        tmp_path,
        [{"type": "user", "uuid": "1", "cwd": "/c", "message": {"content": "a"}}],
        sid="old",
    )
    b = write_jsonl(
        tmp_path,
        [{"type": "user", "uuid": "1", "cwd": "/c", "message": {"content": "b"}}],
        sid="new",
    )
    os.utime(a, (1_000_000, 1_000_000))
    os.utime(b, (2_000_000, 2_000_000))
    assert [r.session_id for r in ClaudeAdapter(root=tmp_path).list_sessions()] == ["new", "old"]


def test_list_on_missing_or_empty_store(tmp_path):
    assert ClaudeAdapter(root=tmp_path / "missing").list_sessions() == []
    (tmp_path / "empty" / "-a").mkdir(parents=True)
    assert ClaudeAdapter(root=tmp_path / "empty").list_sessions() == []


def test_list_is_cheap_for_huge_files(tmp_path):
    """Only the head/tail windows are parsed: a 3 MB middle section is never decoded."""
    head = {
        "type": "user",
        "uuid": "u1",
        "cwd": "/big",
        "timestamp": "2026-12-01T00:00:00.000Z",
        "message": {"content": "start"},
    }
    tail = {"type": "ai-title", "aiTitle": "Big session"}
    last = {
        "type": "assistant",
        "uuid": "u2",
        "parentUuid": "u1",
        "timestamp": "2026-12-02T00:00:00.000Z",
        "message": {"content": [{"type": "text", "text": "end"}]},
    }
    filler = json.dumps({"type": "progress", "blob": "x" * 5000})
    f = write_jsonl(tmp_path, [head] + [filler] * 600 + [tail, last], sid="big")
    assert f.stat().st_size > 3_000_000
    (ref,) = ClaudeAdapter(root=tmp_path).list_sessions(Path("/big"))
    assert (ref.title, ref.updated_at) == ("Big session", "2026-12-02T00:00:00.000Z")


# --------------------------------------------------------------------------- load / ids


def test_load_by_unique_prefix(multi):
    assert multi.load("fork0001").session_id == FORK
    assert multi.load("3f2a").session_id == SCENARIO_ID


def test_load_unknown_and_bad_ids(multi):
    for bad in ("does-not-exist", "", "  ", "../../etc/passwd", "a/b", "..", "\\x"):
        with pytest.raises(SessionNotFound):
            multi.load(bad)


def test_load_ambiguous_prefix(tmp_path):
    write_jsonl(tmp_path, [{"type": "user", "uuid": "1", "message": {"content": "a"}}], sid="abc1")
    write_jsonl(tmp_path, [{"type": "user", "uuid": "1", "message": {"content": "b"}}], sid="abc2")
    ad = ClaudeAdapter(root=tmp_path)
    with pytest.raises(SessionNotFound, match="ambiguous"):
        ad.load("abc")
    assert ad.load("abc1").session_id == "abc1"  # exact beats prefix


def test_load_never_modifies_files(store):
    files = sorted(store.rglob("*.jsonl"))
    before = {f: (f.read_bytes(), f.stat().st_mtime_ns) for f in files}
    ad = ClaudeAdapter(root=store)
    for r in ad.list_sessions():
        ad.load(r.session_id)
    assert {f: (f.read_bytes(), f.stat().st_mtime_ns) for f in files} == before


def test_same_session_in_two_project_dirs_prefers_newest(tmp_path):
    import os

    a = write_jsonl(
        tmp_path,
        [{"type": "user", "uuid": "1", "message": {"content": "old copy"}}],
        slug="-a",
        sid="dup",
    )
    b = write_jsonl(
        tmp_path,
        [{"type": "user", "uuid": "1", "message": {"content": "new copy"}}],
        slug="-b",
        sid="dup",
    )
    os.utime(a, (1_000_000, 1_000_000))
    os.utime(b, (2_000_000, 2_000_000))
    assert texts(ClaudeAdapter(root=tmp_path).load("dup")) == ["new copy"]


# --------------------------------------------------------------------------- branches / mainline


def test_rewound_branch_is_dropped(multi):
    s = multi.load(FORK)
    assert texts(s, "user") == [
        "Add a --verbose flag to the CLI in todo/cli.py.",
        "Use argparse instead, with a -v/--verbose store_true flag.",
    ]
    assert not any("Abandoned" in m.text or "ABANDONED" in m.text for m in s.messages)
    assert any("1 user prompt(s) on abandoned" in w for w in s.warnings)


def test_parallel_tool_calls_keep_both_results(multi):
    s = multi.load(FORK)
    turn = next(m for m in s.messages if len(m.tool_calls) == 2)
    assert [(c.name, c.result) for c in turn.tool_calls] == [
        ("Read", "def main(): ..."),
        ("Read", "# acme-todo"),
    ]
    assert {(f.path, f.action) for f in s.files_touched} == {
        ("todo/cli.py", "read"),
        ("README.md", "read"),
        ("todo/cli.py", "edit"),
    }


def test_turn_duration_and_title_records_are_not_messages(multi):
    s = multi.load(FORK)
    assert s.title == "Add verbose flag"
    assert all(m.text for m in s.messages if not m.tool_calls)


def test_compaction_boundary_keeps_history_and_summary(multi):
    s = multi.load(COMPACT)
    assert texts(s, "user") == [
        "Set up the build for other-proj.",
        "Now add a test target.\n\n[image]",
    ]
    (summary,) = [m for m in s.messages if m.kind == "summary"]
    assert summary.role == "system" and "Makefile skeleton created" in summary.text
    order = [m.kind for m in s.messages]
    assert order.index("summary") > 0  # pre-compaction turns come first
    assert s.warnings == []


def test_sidechain_records_are_ignored(multi):
    s = multi.load(COMPACT)
    assert not any("SIDECHAIN" in m.text for m in s.messages)


def test_tool_result_with_block_list_and_is_error(multi):
    s = multi.load(COMPACT)
    (call,) = [c for m in s.messages for c in m.tool_calls if c.name == "Bash"]
    assert call.result == "test result: FAILED. 3 passed; 2 failed; 0 ignored"
    assert call.is_error is True and call.exit_code is None
    (t,) = s.test_runs
    assert (t.passed, t.failed, t.exit_code) == (3, 2, 1)
    assert [(f.path, f.action) for f in s.files_touched] == [("Makefile", "create")]


def test_missing_parent_and_cycle_are_tolerated(tmp_path):
    rows = [
        {"type": "user", "uuid": "b", "parentUuid": "gone", "message": {"content": "orphan"}},
        {
            "type": "assistant",
            "uuid": "c",
            "parentUuid": "b",
            "message": {"id": "m", "content": [{"type": "text", "text": "ok"}]},
        },
    ]
    write_jsonl(tmp_path, rows)
    s = ClaudeAdapter(root=tmp_path).load("s1")
    assert texts(s) == ["orphan", "ok"] and any("gone" in w for w in s.warnings)

    cyc = [
        {"type": "user", "uuid": "x", "parentUuid": "y", "message": {"content": "one"}},
        {"type": "user", "uuid": "y", "parentUuid": "x", "message": {"content": "two"}},
    ]
    write_jsonl(tmp_path, cyc, sid="s2")
    s = ClaudeAdapter(root=tmp_path).load("s2")
    assert texts(s) == ["one", "two"] and any("cycle" in w for w in s.warnings)


def test_records_without_uuid_use_file_order(multi):
    s = multi.load(LEGACY)
    assert texts(s, "user") == ["Continue fixing legacy parser."]
    assert texts(s, "assistant") == ["On it."]
    assert s.cwd == "/home/dev/legacy-proj" and s.agent_version == "1.0.30"


def test_legacy_summary_and_limit_text(multi):
    s = multi.load(LEGACY)
    assert s.title == "Earlier work on the legacy parser"
    assert s.messages[0].kind == "summary"
    (ev,) = s.limit_events
    assert ev.window is None and ev.resets_at == "2026-12-07T10:40:00Z"
    assert s.messages[-1].kind == "limit"
    assert s.model == "claude-sonnet-4-5"


# --------------------------------------------------------------------------- corrupt / odd input


def test_corrupt_lines_never_raise_and_are_reported(multi):
    s = multi.load(BROKEN)
    joined = " | ".join(s.warnings)
    assert "line 2: invalid JSON" in joined
    assert "line 3: expected a JSON object" in joined
    assert "truncated/partial last line" in joined
    assert "hologram" in joined and "2x" in joined
    assert "mystery" in joined
    assert "cut o" not in " ".join(m.text for m in s.messages)


def test_truncated_last_line_is_skipped(tmp_path):
    f = write_jsonl(tmp_path, [{"type": "user", "uuid": "u", "message": {"content": "hello"}}])
    with f.open("a") as fh:
        fh.write('{"type": "assistant", "uuid": "a", "message": {"conte')  # no newline: mid-append
    s = ClaudeAdapter(root=tmp_path).load("s1")
    assert texts(s) == ["hello"]
    assert s.warnings == [
        "line 2: truncated/partial last line skipped",
        "no record timestamp found; updated_at falls back to the file mtime",
    ]


def test_empty_and_whitespace_files(multi, tmp_path):
    s = multi.load(EMPTY)
    tmp_path = tmp_path / "plain"
    assert s.messages == [] and s.session_id == EMPTY and s.cwd is None
    write_jsonl(tmp_path, ["", "   ", "\t"], sid="blank")
    s = ClaudeAdapter(root=tmp_path).load("blank")
    assert s.messages == [] and s.warnings == [
        "no record timestamp found; updated_at falls back to the file mtime"
    ]
    (tmp_path / "-tmp-proj" / "garbage.jsonl").write_bytes(b"\xff\xfe\x00not json\n")
    s = ClaudeAdapter(root=tmp_path).load("garbage")
    assert s.messages == [] and s.warnings


def test_bom_and_invalid_utf8_are_tolerated(tmp_path):
    d = tmp_path / "-p"
    d.mkdir()
    line = json.dumps({"type": "user", "uuid": "u", "message": {"content": "caf\u00e9"}}).encode()
    bad = json.dumps(
        {"type": "user", "uuid": "v", "parentUuid": "u", "message": {"content": "X"}}
    ).encode()
    (d / "bom.jsonl").write_bytes(
        b"\xef\xbb\xbf" + line + b"\n" + bad.replace(b"X", b"\xff\xfe") + b"\n"
    )
    s = ClaudeAdapter(root=tmp_path).load("bom")
    assert texts(s)[0] == "caf\u00e9" and len(texts(s)) == 2


def test_warning_flood_is_capped(tmp_path):
    write_jsonl(
        tmp_path, ["{bad"] * 200 + [{"type": "user", "uuid": "u", "message": {"content": "hi"}}]
    )
    s = ClaudeAdapter(root=tmp_path).load("s1")
    assert len(s.warnings) == 26 and s.warnings[-1].startswith("... and 176 more")
    assert texts(s) == ["hi"]


def test_non_dict_message_and_content_shapes(tmp_path):
    rows = [
        {"type": "user", "uuid": "1", "message": "just a string"},
        {"type": "user", "uuid": "2", "parentUuid": "1", "message": {"content": None}},
        {
            "type": "user",
            "uuid": "3",
            "parentUuid": "2",
            "message": {"content": [1, "raw text", {"type": "zzz"}]},
        },
        {
            "type": "assistant",
            "uuid": "4",
            "parentUuid": "3",
            "message": {"content": [None, {"type": "text", "text": 5}]},
        },
        {
            "type": "assistant",
            "uuid": "5",
            "parentUuid": "4",
            "message": {"content": [{"type": "tool_use", "name": None, "input": "not-a-dict"}]},
        },
        {"type": "assistant", "uuid": "6", "parentUuid": "5", "timestamp": 12345, "cwd": 7},
        {"uuid": "7"},
        {"type": 5},
    ]
    write_jsonl(tmp_path, rows)
    s = ClaudeAdapter(root=tmp_path).load("s1")
    assert texts(s, "user") == ["raw text"]
    (call,) = [c for m in s.messages for c in m.tool_calls]
    assert call.name == "unknown" and call.arguments == {}
    assert s.cwd is None and s.warnings


def test_user_text_cleanup(multi):
    s = multi.load(BROKEN)
    assert texts(s, "user") == ["/init --force", "Refactor todo/store.py and drop todo/legacy.py."]
    assert texts(s, "system") == ["Initialised."]  # local command output; isMeta caveat dropped
    assert not any("ignore me" in m.text or "Caveat" in m.text for m in s.messages)


def test_thinking_variants(multi):
    s = multi.load(BROKEN)
    assert texts(s, kind="thinking") == ["Plan the refactor."]  # redacted_thinking has no text


def test_api_error_message_kind(multi):
    s = multi.load(BROKEN)
    err = [m for m in s.messages if m.kind == "error"]
    assert [m.text for m in err] == ["API hiccup"] and s.limit_events == []  # server_error != limit


def test_missing_tool_result_is_none(multi):
    s = multi.load(BROKEN)
    calls = (c for m in s.messages for c in m.tool_calls)
    last = next(c for c in calls if c.arguments.get("command") == "pytest")
    assert last.result is None and last.exit_code is None


# --------------------------------------------------------------------------- long content


def test_long_tool_result_truncated_keeping_head_and_tail(multi):
    s = multi.load(LONG)
    (call,) = [c for m in s.messages for c in m.tool_calls]
    assert len(call.result) <= 20_000
    assert call.result.startswith("tests/test_big.py::test_case_00001 PASSED")
    assert "truncated" in call.result
    assert call.result.rstrip().endswith("1 failed, 1198 passed in 12.34s ===========")
    (t,) = s.test_runs
    assert (t.passed, t.failed) == (1198, 1) and len(t.output_tail.splitlines()) == 40


def test_long_user_prompt_is_kept_verbatim(multi):
    s = multi.load(LONG)
    assert len(s.messages[0].text) > 15_000 and s.messages[0].text.startswith("Please review")


def test_truncate_text_bounds():
    assert truncate_text("abc") == "abc"
    for n in (20_001, 20_100, 1_000_000):
        out = truncate_text("x" * n)
        assert len(out) <= 20_000
    assert truncate_text("a" * 100, limit=100) == "a" * 100
    small = truncate_text("0123456789" * 50, limit=200)
    assert len(small) <= 200 and "truncated" in small


# --------------------------------------------------------------------------- files touched


def test_files_touched_actions(multi):
    s = multi.load(BROKEN)
    got = {(f.path, f.action): f.count for f in s.files_touched}
    assert got == {
        ("todo/new_store.py", "create"): 1,  # Write, toolUseResult.type == create
        ("todo/store.py", "edit"): 2,  # Write(update) + sed -i
        ("todo/legacy.py", "delete"): 1,  # rm
        ("todo/b.py", "rename"): 1,  # git mv a b
        ("todo/__init__.py", "create"): 1,  # touch
        ("notes.txt", "edit"): 1,  # echo hi > notes.txt (stderr/dev-null redirects ignored)
    }  # NotebookEdit failed (is_error) -> not counted


def test_files_outside_cwd_stay_absolute_and_inside_become_relative():
    assert relativize("/home/dev/acme-todo/a/b.py", "/home/dev/acme-todo") == "a/b.py"
    assert relativize("/home/dev/acme-todo", "/home/dev/acme-todo") == "."
    assert (
        relativize("/home/dev/acme-todo-x/a.py", "/home/dev/acme-todo")
        == "/home/dev/acme-todo-x/a.py"
    )
    assert relativize("/etc/hosts", "/home/dev/acme-todo") == "/etc/hosts"
    assert relativize("./rel.py", None) == "rel.py"
    assert relativize("/a/b/../c.py", "/a") == "c.py"
    assert relativize("", "/a") == ""


@pytest.mark.parametrize(
    ("cmd", "expected"),
    [
        ("rm -rf build dist", [("build", "delete"), ("dist", "delete")]),
        ("rm -f -- a.txt", [("a.txt", "delete")]),
        ("git rm old.py", [("old.py", "delete")]),
        ("mv a.py pkg/b.py", [("pkg/b.py", "rename")]),
        ("touch x && touch y", [("x", "create"), ("y", "create")]),
        ("sed -i 's/a/b/g' src/m.py", [("src/m.py", "edit")]),
        ("echo hi >> log.txt", [("log.txt", "edit")]),
        ("cmd > out.txt 2>&1", [("out.txt", "edit")]),
        ("ls > /dev/null", []),
        ("cat a.py | grep x", []),
        ("rm $TMPDIR/x *.o", []),
        ("echo 'rm important.py'", []),
        ("cat <<EOF > conf.ini\nrm sneaky.py\nEOF", [("conf.ini", "edit")]),
    ],
)
def test_bash_file_effects(cmd, expected):
    assert bash_file_effects(cmd) == expected


# --------------------------------------------------------------------------- test detection


@pytest.mark.parametrize(
    "cmd",
    [
        "pytest",
        "pytest -x -q tests/",
        "python -m pytest",
        "python3 -m pytest -k foo",
        "uv run pytest",
        "uv run --with x python -m pytest",
        "poetry run pytest",
        ".venv/bin/pytest -q",
        "cd sub && pytest",
        "FOO=1 BAR=2 pytest",
        "sudo pytest",
        "npm test",
        "npm run test:unit -- --ci",
        "npm run test",
        "pnpm test",
        "yarn test --watch=false",
        "bun test",
        "npx jest src",
        "npx vitest run",
        "cargo test --workspace",
        "cargo nextest run",
        "go test ./...",
        "mvn -q test",
        "./gradlew test",
        "dotnet test",
        "make test",
        "tox -e py312",
        "rspec spec/",
        "pytest | tail -20",
        "python -m unittest discover",
    ],
)
def test_is_test_command_positive(cmd):
    assert is_test_command(cmd), cmd


@pytest.mark.parametrize(
    "cmd",
    [
        "pip install pytest",
        "echo pytest",
        "grep -r pytest .",
        "git commit -m 'npm test'",
        "npm install",
        "npm run build",
        "cargo build",
        "go build ./...",
        "ls tests",
        "cat pytest.ini",
        "make build",
        "",
        "   ",
        "python script.py",
        "uv run",
    ],
)
def test_is_test_command_negative(cmd):
    assert not is_test_command(cmd), cmd


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        (
            "=== 2 failed, 14 passed, 1 skipped in 1.20s ===",
            (14, 2, "2 failed, 14 passed, 1 skipped in 1.20s"),
        ),
        ("1 failed, 14 passed in 0.41s", (14, 1, "1 failed, 14 passed in 0.41s")),
        ("12 passed in 0.30s", (12, 0, "12 passed in 0.30s")),
        ("1 error in 0.10s", (0, 1, "1 error in 0.10s")),
        ("3 failed, 2 errors, 5 passed in 1.0s", (5, 5, "3 failed, 2 errors, 5 passed in 1.0s")),
        ("no tests ran in 0.01s", (0, 0, "no tests ran in 0.01s")),
        (
            "Tests:       2 failed, 1 skipped, 9 passed, 12 total",
            (9, 2, "2 failed, 1 skipped, 9 passed, 12 total"),
        ),
        ("  Tests  1 failed | 14 passed (15)", (14, 1, "1 failed | 14 passed (15)")),
        (
            "test result: ok. 5 passed; 0 failed; 0 ignored\ntest result: FAILED. 3 passed; 1 failed;",
            (8, 1, "8 passed; 1 failed"),
        ),
        ("--- FAIL: TestA (0.00s)\nFAIL\nFAIL\tpkg\t0.1s", (0, 1, "0 ok, 1 failed")),
        ("ok  \tpkg/a\t0.1s\nok  \tpkg/b\t0.2s", (2, 0, "2 ok, 0 failed")),
        ("something unparseable\n\nlast line here\n", (None, None, "last line here")),
        ("", (None, None, "")),
    ],
)
def test_parse_test_output(output, expected):
    assert parse_test_output(output) == expected


def test_npm_and_pipeline_test_runs_from_broken_fixture(multi):
    s = multi.load(BROKEN)
    cmds = [t.command for t in s.test_runs]
    assert cmds == [
        "FOO=1 npm run test:unit -- --ci",
        "cd /home/dev/acme-todo && uv run python -m pytest tests -q",
        "pytest",
    ]
    npm, pyt, unfinished = s.test_runs
    assert (npm.passed, npm.failed, npm.exit_code) == (9, 2, 1)
    assert (pyt.passed, pyt.failed) == (2, 1)  # result came from toolUseResult.stdout
    assert (unfinished.exit_code, unfinished.passed, unfinished.summary) == (None, None, "")
    # `echo pytest; pip install pytest` is not a test run
    assert len(cmds) == 3


def test_passing_run_keeps_zero_exit(tmp_path):
    rows = [
        {
            "type": "assistant",
            "uuid": "a",
            "timestamp": "2026-12-01T00:00:00Z",
            "message": {
                "id": "m",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "t",
                        "name": "Bash",
                        "input": {"command": "pytest -q"},
                    }
                ],
            },
        },
        {
            "type": "user",
            "uuid": "b",
            "parentUuid": "a",
            "message": {
                "content": [
                    {"type": "tool_result", "tool_use_id": "t", "content": "15 passed in 0.2s"}
                ]
            },
        },
    ]
    write_jsonl(tmp_path, rows)
    (t,) = ClaudeAdapter(root=tmp_path).load("s1").test_runs
    assert (t.exit_code, t.passed, t.failed) == (0, 15, 0)


# --------------------------------------------------------------------------- limits


def test_limit_info_variants(tmp_path):
    def synth(**kw):
        d = {
            "type": "assistant",
            "uuid": kw.pop("u"),
            "parentUuid": kw.pop("p", None),
            "timestamp": "2026-12-01T00:00:00.000Z",
            "isApiErrorMessage": True,
            "message": {
                "model": "<synthetic>",
                "content": [{"type": "text", "text": kw.pop("text", "limit")}],
            },
        }
        d.update(kw)
        return d

    rows = [
        synth(
            u="1",
            apiError="usage_limit_reached",
            quotaLimits={
                "status": "rejected",
                "resetsAt": 1796640000,
                "rateLimitType": "seven_day",
            },
        ),
        synth(
            u="2",
            p="1",
            error="rate_limit",
            apiErrorParams={
                "rate_limit_info": {"rateLimitType": "five_hour", "resetsAt": 1796640000000}
            },
        ),  # epoch ms
        synth(u="3", p="2", error="rate_limit", quotaLimits={"resetsAt": "2026-12-09T00:00:00Z"}),
        synth(u="4", p="3", error="authentication_failed", text="please log in"),
        synth(u="5", p="4", error="rate_limit", quotaLimits={"resetsAt": "garbage"}),
    ]
    write_jsonl(tmp_path, rows)
    s = ClaudeAdapter(root=tmp_path).load("s1")
    got = [(e.window, e.resets_at) for e in s.limit_events]
    assert got == [
        ("seven_day", "2026-12-07T10:40:00Z"),
        ("five_hour", "2026-12-07T10:40:00Z"),
        (None, "2026-12-09T00:00:00Z"),
        (None, "garbage"),
    ]
    assert [m.kind for m in s.messages] == ["limit", "limit", "limit", "error", "limit"]


def test_iso_from_epoch():
    assert iso_from_epoch(0) == "1970-01-01T00:00:00Z"
    assert iso_from_epoch("1796640000") == "2026-12-07T10:40:00Z"
    assert iso_from_epoch(1796640000.9) == "2026-12-07T10:40:00Z"
    assert iso_from_epoch(True) is None and iso_from_epoch(None) is None
    assert iso_from_epoch("") is None and iso_from_epoch([]) is None
    assert iso_from_epoch(10**30) is None


# --------------------------------------------------------------------------- integration with core


def test_cli_list_uses_adapter(monkeypatch, capsys):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(HOME_FIX / ".claude"))
    assert main(["list", "--agent", "claude", "--cwd", str(ACME)]) == 0
    out = capsys.readouterr().out
    assert SCENARIO_ID in out and "Fix due-date timezone parsing" in out
    assert "not implemented" not in out


def test_build_pack_from_claude_session_redacts(adapter, tmp_path):
    from hop.pack import build_pack

    s = adapter.load(SCENARIO_ID)
    pack = build_pack(tmp_path, s)
    blob = json.dumps(pack.to_dict())
    assert pack.source_agent == "claude" and pack.session_id == SCENARIO_ID
    assert pack.facts.goal.startswith("The test test_parse_due_date")
    assert pack.last_test_run and pack.last_test_run.failed == 1
    assert pack.limit_event and pack.limit_event.window == "five_hour"
    assert "AKIAIOSFODNN7EXAMPLE" not in blob and "hunter2hunter2" not in blob


def test_parse_session_accepts_plain_path(tmp_path):
    f = write_jsonl(
        tmp_path, [{"type": "user", "uuid": "u", "message": {"content": "hi"}}], sid="zzz"
    )
    s = parse_session(f)
    assert s.session_id == "zzz" and texts(s) == ["hi"]


def test_unbalanced_quotes_do_not_raise():
    assert bash_file_effects("unterminated 'quote > f") == [("f", "edit")]  # whitespace fallback
    assert is_test_command('pytest "unterminated')


# --------------------------------------------------------------------------- SessionRef.git_branch / model


def test_list_fills_git_branch_and_model(multi):
    ref = {r.session_id: r for r in multi.list_sessions()}
    assert ref[SCENARIO_ID].git_branch == "fix/due-date-tz"
    assert ref[SCENARIO_ID].model == "claude-sonnet-4-5"  # never the "<synthetic>" limit line
    assert ref[COMPACT].git_branch == "dev"
    assert ref[LEGACY].git_branch == "main"
    assert ref[EMPTY].git_branch is None and ref[EMPTY].model is None


def test_list_branch_and_model_use_newest_record(tmp_path):
    rows = [
        {"type": "user", "uuid": "1", "gitBranch": "old-branch", "message": {"content": "hi"}},
        {
            "type": "assistant",
            "uuid": "2",
            "parentUuid": "1",
            "gitBranch": "old-branch",
            "message": {
                "id": "m1",
                "model": "claude-old",
                "content": [{"type": "text", "text": "a"}],
            },
        },
        {
            "type": "assistant",
            "uuid": "3",
            "parentUuid": "2",
            "gitBranch": "new-branch",
            "message": {
                "id": "m2",
                "model": "claude-new",
                "content": [{"type": "text", "text": "b"}],
            },
        },
        {
            "type": "assistant",
            "uuid": "4",
            "parentUuid": "3",
            "message": {
                "id": "m3",
                "model": "<synthetic>",
                "content": [{"type": "text", "text": "x"}],
            },
        },
        {"type": "ai-title", "aiTitle": "t"},
    ]
    write_jsonl(tmp_path, rows)
    (ref,) = ClaudeAdapter(root=tmp_path).list_sessions()
    assert (ref.git_branch, ref.model) == ("new-branch", "claude-new")


def test_list_branch_and_model_ignore_bad_types(tmp_path):
    rows = [
        {"type": "user", "uuid": "1", "gitBranch": 5, "message": {"content": "hi"}},
        {
            "type": "assistant",
            "uuid": "2",
            "parentUuid": "1",
            "message": {"model": ["x"], "content": []},
        },
        {"type": "assistant", "uuid": "3", "parentUuid": "2", "message": "not a dict"},
    ]
    write_jsonl(tmp_path, rows)
    (ref,) = ClaudeAdapter(root=tmp_path).list_sessions()
    assert ref.git_branch is None and ref.model is None


# --------------------------------------------------------------------------- empty files / mtime fallback

FB = "no record timestamp found; updated_at falls back to the file mtime"


def _mtime_iso(path: Path) -> str:
    from datetime import datetime, timezone

    dt = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def test_empty_file_is_listed_with_mtime(multi, store):
    refs = {r.session_id: r for r in multi.list_sessions()}
    assert EMPTY in refs
    ref = refs[EMPTY]
    (path,) = store.rglob(f"{EMPTY}.jsonl")
    assert ref.updated_at == _mtime_iso(path)
    assert ref.cwd is None and ref.title is None and ref.path == str(path)


def test_load_empty_file_reports_mtime_fallback(multi):
    s = multi.load(EMPTY)
    assert s.messages == [] and s.updated_at is not None
    assert s.warnings == [FB]
    assert s.updated_at == _mtime_iso(Path(s.source_path))


def test_list_and_load_agree_on_mtime_fallback(tmp_path):
    import os

    f = write_jsonl(tmp_path, [{"type": "user", "uuid": "u", "message": {"content": "no ts"}}])
    os.utime(f, (1_700_000_000, 1_700_000_000))
    ad = ClaudeAdapter(root=tmp_path)
    (ref,) = ad.list_sessions()
    s = ad.load("s1")
    assert ref.updated_at == s.updated_at == "2023-11-14T22:13:20.000Z"
    assert FB in s.warnings


def test_unreadable_timestamps_fall_back_to_mtime(tmp_path):
    rows = [
        {"type": "user", "uuid": "u", "timestamp": "not a date", "message": {"content": "a"}},
        {
            "type": "assistant",
            "uuid": "v",
            "parentUuid": "u",
            "timestamp": 12345,
            "message": {"content": [{"type": "text", "text": "b"}]},
        },
    ]
    write_jsonl(tmp_path, rows)
    ad = ClaudeAdapter(root=tmp_path)
    (ref,) = ad.list_sessions()
    assert ref.updated_at == _mtime_iso(Path(ref.path))
    assert FB in ad.load("s1").warnings


def test_record_timestamp_wins_over_mtime(tmp_path):
    import os

    f = write_jsonl(
        tmp_path,
        [
            {
                "type": "user",
                "uuid": "u",
                "timestamp": "2026-01-01T00:00:00.000Z",
                "message": {"content": "a"},
            }
        ],
    )
    os.utime(f, (1_900_000_000, 1_900_000_000))  # mtime far in the future must not be used
    ad = ClaudeAdapter(root=tmp_path)
    (ref,) = ad.list_sessions()
    assert ref.updated_at == "2026-01-01T00:00:00.000Z"
    s = ad.load("s1")
    assert s.updated_at == "2026-01-01T00:00:00.000Z" and FB not in s.warnings


def test_updated_at_is_last_record_not_max(tmp_path):
    """Contract v1.1: updated_at = timestamp of the LAST record in the file."""
    rows = [
        {
            "type": "user",
            "uuid": "u",
            "timestamp": "2026-01-01T00:00:00.000Z",
            "message": {"content": "a"},
        },
        {
            "type": "assistant",
            "uuid": "v",
            "parentUuid": "u",
            "timestamp": "2026-01-03T00:00:00.000Z",
            "message": {"content": [{"type": "text", "text": "b"}]},
        },
        {"type": "system", "uuid": "w", "parentUuid": "v", "timestamp": "2026-01-02T00:00:00.000Z"},
    ]
    write_jsonl(tmp_path, rows)
    ad = ClaudeAdapter(root=tmp_path)
    (ref,) = ad.list_sessions()
    assert ref.updated_at == "2026-01-02T00:00:00.000Z"
    assert ad.load("s1").updated_at == "2026-01-02T00:00:00.000Z"


def test_extra_fixtures_are_plain_jsonl():
    files = list(EXTRA_FIX.rglob("*.jsonl"))
    assert len(files) == 6
    assert not list(EXTRA_FIX.rglob("*.txt.jsonl")) and not list(EXTRA_FIX.rglob("*.jsonl.txt"))


# --------------------------------------------------------------------------- empty file must never be "newest"


def _repro_store(tmp_path: Path) -> tuple[Path, Path, str]:
    """Core's repro: fake HOME with a real fixture session (mtime 2 h ago) + 0-byte file (mtime now)."""
    import os
    import time

    home = tmp_path / "home"
    projects = home / ".claude" / "projects"
    src = HOME_FIX / ".claude" / "projects" / "-home-dev-acme-todo" / f"{SCENARIO_ID}.jsonl"
    slug_dir = projects / "-home-dev-acme-todo"
    slug_dir.mkdir(parents=True)
    real = slug_dir / f"{SCENARIO_ID}.jsonl"
    shutil.copyfile(src, real)
    empty = slug_dir / f"{EMPTY}.jsonl"
    empty.write_bytes(b"")
    now = time.time()
    os.utime(real, (now - 7200, now - 7200))
    os.utime(empty, (now, now))
    return home, slug_dir, SCENARIO_ID


def test_empty_file_never_first_adapter_level(tmp_path):
    home, _slug, real_id = _repro_store(tmp_path)
    ad = ClaudeAdapter(root=home)
    assert [r.session_id for r in ad.list_sessions(ACME)] == [real_id]
    ids = [r.session_id for r in ad.list_sessions()]
    assert ids == [real_id, EMPTY]  # unfiltered listing still shows the empty file, at the end


def test_empty_file_only_store_still_lists_it(tmp_path):
    d = tmp_path / "-home-dev-acme-todo"
    d.mkdir()
    (d / f"{EMPTY}.jsonl").write_bytes(b"")
    ad = ClaudeAdapter(root=tmp_path)
    assert [r.session_id for r in ad.list_sessions()] == [EMPTY]
    # ... but a cwd filter cannot attribute it to a project
    assert ad.list_sessions(ACME) == []
    assert ad.detect() is True


def test_garbage_only_file_is_treated_like_empty(tmp_path):
    import os
    import time

    home, slug_dir, real_id = _repro_store(tmp_path)
    (slug_dir / f"{EMPTY}.jsonl").unlink()
    junk = slug_dir / "junk0001-aaaa-4bbb-8ccc-000000000009.jsonl"
    junk.write_text("not json at all\n")
    now = time.time()
    os.utime(junk, (now + 60, now + 60))
    ad = ClaudeAdapter(root=home)
    assert [r.session_id for r in ad.list_sessions(ACME)] == [real_id]
    assert [r.session_id for r in ad.list_sessions()] == [real_id, junk.stem]


def test_pack_picks_real_session_not_empty_file(tmp_path, monkeypatch, capsys):
    import json

    home, _slug, real_id = _repro_store(tmp_path)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / ".claude"))
    # the fixture session was recorded in /home/dev/acme-todo; use that as R (never created on disk)
    rc = main(
        [
            "pack",
            "--from",
            "claude",
            "--cwd",
            str(ACME),
            "--to",
            "codex",
            "--out",
            str(tmp_path / "out"),
        ]
    )
    assert rc == 0
    (pack_json,) = (tmp_path / "out").glob("pack-*.json")
    data = json.loads(pack_json.read_text())
    assert data["session_id"] == real_id
    assert data["facts"]["goal"].startswith("The test test_parse_due_date")


def _repro_store_for(tmp_path: Path, r: Path) -> Path:
    """Same repro, but the real session's recorded cwd is rewritten to ``r`` (a temp directory)."""
    import os
    import time

    home = tmp_path / "home2"
    src = HOME_FIX / ".claude" / "projects" / "-home-dev-acme-todo" / f"{SCENARIO_ID}.jsonl"
    slug_dir = home / ".claude" / "projects" / encode_cwd(r)
    slug_dir.mkdir(parents=True)
    real = slug_dir / f"{SCENARIO_ID}.jsonl"
    real.write_text(src.read_text().replace('"/home/dev/acme-todo"', json.dumps(str(r))))
    empty = slug_dir / f"{EMPTY}.jsonl"
    empty.write_bytes(b"")
    now = time.time()
    os.utime(real, (now - 7200, now - 7200))
    os.utime(empty, (now, now))
    return home


def test_resume_dry_run_picks_real_session_not_empty_file(tmp_path, monkeypatch):
    r = tmp_path / "repo"
    r.mkdir()
    home = _repro_store_for(tmp_path, r)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / ".claude"))
    assert main(["resume", "--from", "claude", "--to", "codex", "--dry-run", "--cwd", str(r)]) == 0
    (pack_json,) = (r / ".hop").glob("pack-*.json")
    assert json.loads(pack_json.read_text())["session_id"] == SCENARIO_ID
