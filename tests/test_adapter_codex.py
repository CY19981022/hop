"""Codex CLI adapter tests. OWNER: module C. Synthetic fixtures only (never the real ~/.codex)."""

from __future__ import annotations

import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path

import pytest

from hop.adapters import get_adapter
from hop.adapters.base import SessionNotFound
from hop.adapters.codex import CodexAdapter
from hop.adapters.codex_parse import parse_reset_text, strip_injected
from hop.adapters.codex_tools import (
    argv_to_text,
    decode_output,
    is_test_command,
    parse_changes,
    parse_patch,
    rel_path,
    shell_reads,
    summarize_test_output,
    truncate_result,
)

CWD = "/home/dev/acme-todo"
BASE_ID = "0198f3a2-5d1e-7c4b-b6a0-2e9f8d7c6b5a"
RESUMED_ID = "0198f9b0-aaaa-7bbb-8ccc-0123456789ab"


@pytest.fixture
def base_adapter(fixtures) -> CodexAdapter:
    return CodexAdapter(root=fixtures / "codex" / "home")


@pytest.fixture
def store(tmp_path, fixtures) -> Path:
    """tmp CODEX_HOME: the shared scenario + the resumed/corrupted session (both under home/)."""
    shutil.copytree(fixtures / "codex" / "home" / ".codex", tmp_path / ".codex")
    return tmp_path


# ------------------------------------------------------------------ registry / roots


def test_registered_and_implemented():
    ad = get_adapter("codex")
    assert ad.implemented and ad.name == "codex" and ad.display_name == "Codex CLI"


def test_root_forms_all_work(fixtures):
    home = fixtures / "codex" / "home"
    for root in (home, home / ".codex", home / ".codex" / "sessions"):
        refs = CodexAdapter(root=root).list_sessions()
        assert [r.session_id for r in refs] == [RESUMED_ID, BASE_ID]


def test_default_root_honours_codex_home(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "ch"))
    assert get_adapter("codex").root == tmp_path / "ch" / "sessions"


def test_missing_root_is_empty(tmp_path):
    ad = CodexAdapter(root=tmp_path / "nope")
    assert ad.detect() is False and ad.list_sessions() == []
    with pytest.raises(SessionNotFound):
        ad.load("x")


# ------------------------------------------------------------------ listing


def test_list_sessions_fields(base_adapter):
    ref = next(r for r in base_adapter.list_sessions() if r.session_id == BASE_ID)
    assert ref.agent == "codex" and ref.session_id == BASE_ID and ref.cwd == CWD
    assert ref.updated_at == "2026-12-07T01:14:53.100Z"
    assert ref.title and ref.title.startswith("The test test_parse_due_date")
    assert ref.path and ref.path.endswith(f"{BASE_ID}.jsonl")


def test_list_filters_by_cwd_and_orders_newest_first(store):
    ad = CodexAdapter(root=store)
    refs = ad.list_sessions()
    assert [r.session_id for r in refs] == [RESUMED_ID, BASE_ID]
    assert [r.session_id for r in ad.list_sessions(Path(CWD))] == [RESUMED_ID, BASE_ID]
    assert ad.list_sessions(Path("/somewhere/else")) == []
    assert ad.list_sessions(Path(CWD + "/")) != []  # trailing slash tolerated


def test_list_cwd_comes_from_session_meta_not_path(store):
    other = store / ".codex" / "sessions" / "2026" / "12" / "09"
    other.mkdir(parents=True)
    f = other / "rollout-2026-12-09T00-00-00-11111111-2222-3333-4444-555555555555.jsonl"
    meta = {"id": "11111111-2222-3333-4444-555555555555", "cwd": "/home/dev/other"}
    f.write_text(
        json.dumps({"timestamp": "2026-12-09T00:00:00Z", "type": "session_meta", "payload": meta})
        + "\n"
    )
    ad = CodexAdapter(root=store)
    assert [r.session_id for r in ad.list_sessions(Path("/home/dev/other"))] == [
        "11111111-2222-3333-4444-555555555555"
    ]
    assert ad.list_sessions()[0].session_id.startswith("11111111")  # newest first


def test_list_survives_garbage_files(store):
    d = store / ".codex" / "sessions" / "2026" / "12" / "10"
    d.mkdir(parents=True)
    (d / "rollout-2026-12-10T00-00-00-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee.jsonl").write_bytes(
        b"\xff\xfe not json\n{broken"
    )
    (d / "notes.txt").write_text("ignore me")
    ids = [r.session_id for r in CodexAdapter(root=store).list_sessions(Path(CWD))]
    assert ids == [RESUMED_ID, BASE_ID]  # garbage file has no cwd -> filtered out


def test_archived_sessions_load_but_do_not_list(store):
    arch = store / ".codex" / "archived_sessions"
    arch.mkdir()
    sid = "99999999-8888-7777-6666-555555555555"
    (arch / f"rollout-2026-11-01T00-00-00-{sid}.jsonl").write_text(
        json.dumps(
            {
                "timestamp": "2026-11-01T00:00:00Z",
                "type": "session_meta",
                "payload": {"id": sid, "cwd": CWD},
            }
        )
        + "\n"
    )
    ad = CodexAdapter(root=store)
    assert sid not in [r.session_id for r in ad.list_sessions()]
    assert ad.load(sid).session_id == sid


# ------------------------------------------------------------------ load: the shared scenario


def test_load_shared_scenario(base_adapter):
    s = base_adapter.load(BASE_ID)
    assert s.agent == "codex" and s.session_id == BASE_ID and s.cwd == CWD
    assert s.git_branch == "fix/due-date-tz" and s.model == "gpt-5-codex"
    assert s.agent_version == "0.174.0"
    assert s.started_at == "2026-12-07T01:14:20.000Z"
    assert s.updated_at == "2026-12-07T01:14:53.100Z"
    assert s.source_path and s.source_path.endswith(".jsonl")
    assert s.warnings == []

    users = [m for m in s.messages if m.role == "user"]
    assert len(users) == 1  # injected <environment_context> / permissions are not prompts
    assert "test_parse_due_date" in users[0].text and "todo/parser.py" in users[0].text
    assert s.title and s.title.startswith("The test test_parse_due_date")

    assistants = [m for m in s.messages if m.role == "assistant" and m.kind == "message" and m.text]
    assert [m.text for m in assistants] == [
        "strptime has no offset support; I'll patch the parser."
    ]
    assert any(m.kind == "thinking" and m.text == "Run the tests first" for m in s.messages)

    calls = [tc for m in s.messages for tc in m.tool_calls]
    assert [c.name for c in calls] == ["shell", "apply_patch", "shell", "shell"]
    assert calls[0].arguments["command"] == ["bash", "-lc", "pytest -x -q"]
    assert (
        calls[0].exit_code == 1 and calls[0].is_error and "1 failed, 14 passed" in calls[0].result
    )
    assert calls[1].exit_code == 0 and not calls[1].is_error
    assert "AKIAIOSFODNN7EXAMPLE" in calls[3].result  # adapters never redact


def test_shared_scenario_test_runs(base_adapter):
    s = base_adapter.load(BASE_ID)
    assert len(s.test_runs) == 2  # `env | grep ...` is not a test run
    for tr in s.test_runs:
        assert tr.command == "pytest -x -q" and tr.exit_code == 1
        assert (tr.passed, tr.failed) == (14, 1)
        assert tr.summary == "1 failed, 14 passed in 0.41s"
        assert tr.source == "session" and tr.timestamp
        assert "1 failed, 14 passed" in tr.output_tail
    assert s.test_runs[0].timestamp < s.test_runs[1].timestamp


def test_shared_scenario_files_touched(base_adapter):
    s = base_adapter.load(BASE_ID)
    assert [(f.path, f.action, f.count) for f in s.files_touched] == [("todo/parser.py", "edit", 1)]


def test_shared_scenario_limit_event(base_adapter):
    s = base_adapter.load(BASE_ID)
    (ev,) = s.limit_events  # the 100% token_count and the error are the same event
    assert ev.agent == "codex" and ev.window == "five_hour"
    assert ev.message.startswith("You\u2019ve hit your usage limit.")
    assert ev.timestamp == "2026-12-07T01:14:53.000Z"
    # token_count 01:14:52Z + resets_in_seconds 7200 (structured beats locale text)
    assert ev.resets_at == "2026-12-07T03:14:52Z"
    assert any(m.kind == "limit" and m.role == "system" for m in s.messages)


def test_load_by_prefix_and_ambiguity(store):
    ad = CodexAdapter(root=store)
    assert ad.load("0198f3a2").session_id == BASE_ID
    assert ad.load(BASE_ID.upper()).session_id == BASE_ID
    with pytest.raises(SessionNotFound):
        ad.load("0198f")  # matches both sessions
    with pytest.raises(SessionNotFound):
        ad.load("deadbeef")
    with pytest.raises(SessionNotFound):
        ad.load("  ")


# ------------------------------------------------------------------ resumed + corrupted session


@pytest.fixture
def resumed(store):
    return CodexAdapter(root=store).load(RESUMED_ID)


def test_resumed_segments_are_merged(resumed):
    s = resumed
    assert s.session_id == RESUMED_ID and s.cwd == CWD
    assert s.agent_version == "0.174.0" and s.git_branch == "fix/due-date-tz-2"  # latest wins
    assert s.model == "gpt-5.1-codex"
    assert any("resumed/continued segment #2" in w for w in s.warnings)
    assert any("duplicated record" in w for w in s.warnings)  # replayed history dropped
    users = [m.text for m in s.messages if m.role == "user"]
    assert users == [
        "Fix the failing test_parse_due_date in todo/parser.py (timezone offsets).",
        "Continue: also add a regression test and remove the old helper.",
    ]


def test_injected_blocks_are_stripped_from_prompts(resumed):
    for m in resumed.messages:
        assert "AGENTS.md" not in m.text and "<environment_context>" not in m.text
        assert "<INSTRUCTIONS>" not in m.text


def test_corrupt_and_unknown_records_become_warnings(resumed):
    w = "\n".join(resumed.warnings)
    assert "invalid JSON, skipped" in w and "not a JSON object" in w
    assert "future_envelope x1" in w and "event_msg/brand_new_event x1" in w
    assert "response_item/hologram x1" in w
    assert "tool output without a matching call x1" in w


def test_resumed_files_touched(resumed):
    got = {(f.path, f.action): f.count for f in resumed.files_touched}
    assert got == {
        ("todo/parser.py", "edit"): 1,
        ("tests/test_tz.py", "create"): 1,
        ("todo/old_helper.py", "delete"): 1,
        ("todo/utils.py", "rename"): 1,
        ("todo/parser.py", "read"): 1,
    }
    assert not any("never_applied" in f.path for f in resumed.files_touched)  # failed patch


def test_resumed_test_runs_use_exec_command_formats(resumed):
    runs = resumed.test_runs
    assert [(r.exit_code, r.passed, r.failed) for r in runs] == [
        (1, 0 + 14, 1),
        (1, 14, 1),
        (0, 16, 0),
    ]
    assert runs[0].command.startswith("python -m pytest")
    assert runs[1].command.startswith("cd /home/dev/acme-todo && uv run pytest")
    assert runs[2].command == "pytest -q" and runs[2].summary == "16 passed in 0.60s"


def test_compaction_and_error_messages(resumed):
    kinds = {(m.role, m.kind) for m in resumed.messages}
    assert ("system", "summary") in kinds and ("system", "error") in kinds
    assert not resumed.limit_events  # 85 % usage is not a limit event


def test_final_assistant_answer_present(resumed):
    last = [m for m in resumed.messages if m.role == "assistant" and m.text and m.kind == "message"]
    assert last[-1].text.startswith("Done: parser fixed")


# ------------------------------------------------------------------ robustness


def _write(tmp_path: Path, lines: list[str], tail: str = "") -> Path:
    sid = "abcdef01-2345-6789-abcd-ef0123456789"
    d = tmp_path / "sessions" / "2026" / "12" / "11"
    d.mkdir(parents=True)
    (d / f"rollout-2026-12-11T00-00-00-{sid}.jsonl").write_text("\n".join(lines) + tail)
    return tmp_path / "sessions"


def _meta() -> str:
    return json.dumps(
        {
            "timestamp": "2026-12-11T00:00:00Z",
            "type": "session_meta",
            "payload": {"id": "abcdef01-2345-6789-abcd-ef0123456789", "cwd": "/w"},
        }
    )


def test_truncated_last_line_does_not_raise(tmp_path):
    user = json.dumps(
        {
            "timestamp": "2026-12-11T00:00:01Z",
            "type": "event_msg",
            "payload": {"type": "user_message", "message": "hello"},
        }
    )
    root = _write(tmp_path, [_meta(), user], tail='\n{"timestamp": "2026-12-11T00:00:02Z", "ty')
    s = CodexAdapter(root=root).load("abcdef01")
    assert [m.text for m in s.messages] == ["hello"]
    assert any("truncated last line" in w for w in s.warnings)
    assert CodexAdapter(root=root).list_sessions()[0].cwd == "/w"


def test_empty_and_meta_less_files(tmp_path):
    root = _write(tmp_path, [""])
    s = CodexAdapter(root=root).load("abcdef01")
    assert s.messages == [] and s.cwd is None
    root2 = _write(tmp_path / "b", ['{"foo": 1}', "42", '"str"', "null"])
    s2 = CodexAdapter(root=root2).load("abcdef01")
    assert s2.messages == [] and s2.warnings


def test_weird_field_shapes_never_raise(tmp_path):
    ts = "2026-12-11T00:00:0"
    recs = [
        {
            "timestamp": ts + "1Z",
            "type": "response_item",
            "payload": {"type": "message", "role": "user", "content": 5},
        },
        {
            "timestamp": ts + "2Z",
            "type": "response_item",
            "payload": {
                "type": "function_call",
                "name": "shell",
                "arguments": "{bad",
                "call_id": "c1",
            },
        },
        {
            "timestamp": ts + "3Z",
            "type": "response_item",
            "payload": {
                "type": "function_call_output",
                "call_id": "c1",
                "output": [{"type": "input_text", "text": "boom"}],
            },
        },
        {
            "timestamp": 12345,
            "type": "event_msg",
            "payload": {"type": "token_count", "rate_limits": "x"},
        },
        {
            "timestamp": ts + "4Z",
            "type": "event_msg",
            "payload": {"type": "user_message", "message": None},
        },
        {
            "timestamp": ts + "5Z",
            "type": "event_msg",
            "payload": {
                "type": "error",
                "message": None,
                "codex_error_info": {"usage_limit_exceeded": {}},
            },
        },
        {"timestamp": ts + "6Z", "type": "turn_context", "payload": {"model": 7}},
        {"timestamp": ts + "7Z", "type": "event_msg"},
        {
            "type": "response_item",
            "payload": {"type": "function_call", "arguments": {"cmd": "pytest"}},
        },
    ]
    root = _write(tmp_path, [_meta(), *map(json.dumps, recs)])
    s = CodexAdapter(root=root).load("abcdef01")
    assert any("not valid JSON" in w for w in s.warnings)
    (call,) = [tc for m in s.messages for tc in m.tool_calls if tc.id == "c1"]
    assert call.result == "boom" and call.arguments == {"_raw": "{bad"}
    assert len(s.limit_events) == 1  # dict-shaped codex_error_info is recognised


def test_zst_rollout_is_skipped_with_warning(tmp_path):
    d = tmp_path / "sessions" / "2026" / "12" / "11"
    d.mkdir(parents=True)
    sid = "abcdef01-2345-6789-abcd-ef0123456789"
    (d / f"rollout-2026-12-11T00-00-00-{sid}.jsonl.zst").write_bytes(b"\x28\xb5\x2f\xfd")
    s = CodexAdapter(root=tmp_path / "sessions").load(sid)
    assert s.messages == [] and any(".zst" in w for w in s.warnings)


def test_legacy_flat_layout(tmp_path):
    d = tmp_path / "sessions"
    d.mkdir()
    sid = "abcdef01-2345-6789-abcd-ef0123456789"
    lines = [
        {"id": sid, "timestamp": "2025-08-01T00:00:00Z", "instructions": "x"},
        {
            "type": "message",
            "role": "user",
            "content": [{"type": "input_text", "text": "legacy hi"}],
        },
        {
            "type": "message",
            "role": "assistant",
            "content": [{"type": "output_text", "text": "legacy yo"}],
        },
        {"record_type": "state"},
    ]
    (d / f"rollout-2025-08-01T00-00-00-{sid}.jsonl").write_text("\n".join(map(json.dumps, lines)))
    s = CodexAdapter(root=d).load(sid)
    assert [(m.role, m.text) for m in s.messages] == [
        ("user", "legacy hi"),
        ("assistant", "legacy yo"),
    ]


def test_adapter_never_writes(store):
    before = {p: p.stat().st_mtime_ns for p in store.rglob("*") if p.is_file()}
    ad = CodexAdapter(root=store)
    ad.list_sessions()
    ad.load(RESUMED_ID)
    assert before == {p: p.stat().st_mtime_ns for p in store.rglob("*") if p.is_file()}


def test_tool_result_is_truncated(tmp_path):
    big = "x" * 50_000 + "\n3 passed in 0.1s"
    recs = [
        {
            "timestamp": "2026-12-11T00:00:01Z",
            "type": "response_item",
            "payload": {
                "type": "function_call",
                "name": "shell",
                "arguments": json.dumps({"command": ["bash", "-lc", "pytest"]}),
                "call_id": "c",
            },
        },
        {
            "timestamp": "2026-12-11T00:00:02Z",
            "type": "response_item",
            "payload": {"type": "function_call_output", "call_id": "c", "output": big},
        },
    ]
    root = _write(tmp_path, [_meta(), *map(json.dumps, recs)])
    s = CodexAdapter(root=root).load("abcdef01")
    res = s.messages[0].tool_calls[0].result
    assert res is not None and len(res) <= 20_000 and res.endswith("3 passed in 0.1s")
    assert s.test_runs[0].summary == "3 passed in 0.1s" and s.test_runs[0].passed == 3


# ------------------------------------------------------------------ limit details


def _token(ts: str, primary: float, secs: int = 600) -> str:
    return json.dumps(
        {
            "timestamp": ts,
            "type": "event_msg",
            "payload": {
                "type": "token_count",
                "info": None,
                "rate_limits": {
                    "primary": {
                        "used_percent": primary,
                        "window_minutes": 300,
                        "resets_in_seconds": secs,
                    },
                    "secondary": {
                        "used_percent": 12.0,
                        "window_minutes": 10080,
                        "resets_in_seconds": 90000,
                    },
                },
            },
        }
    )


def test_token_count_at_100_percent_is_a_limit_event_even_without_error(tmp_path):
    root = _write(
        tmp_path,
        [
            _meta(),
            _token("2026-12-11T00:00:10Z", 80.0),
            _token("2026-12-11T00:00:20Z", 100.0),
            _token("2026-12-11T00:00:30Z", 100.0, 560),
        ],
    )
    (ev,) = CodexAdapter(root=root).load("abcdef01").limit_events
    assert ev.window == "five_hour" and ev.resets_at == "2026-12-11T00:10:20Z"
    assert "%" not in ev.message and ev.used_percent == 100.0
    assert "resets at 2026-12-11T00:10:20Z" in ev.message


def test_error_without_snapshot_falls_back_to_text_time(tmp_path):
    err = json.dumps(
        {
            "timestamp": "2026-12-11T00:00:10Z",
            "type": "event_msg",
            "payload": {
                "type": "error",
                "codex_error_info": "usage_limit_exceeded",
                "message": "You\u2019ve hit your usage limit. Try again at Dec 12th, 2026 3:42 PM.",
            },
        }
    )
    s = CodexAdapter(root=_write(tmp_path, [_meta(), err])).load("abcdef01")
    (ev,) = s.limit_events
    assert ev.window is None
    expect = datetime(2026, 12, 12, 15, 42).astimezone().astimezone(timezone.utc)
    assert ev.resets_at == expect.isoformat(timespec="seconds").replace("+00:00", "Z")
    assert any("assumed to be local" in w for w in s.warnings)


def test_try_again_later_has_no_reset_time(tmp_path):
    err = json.dumps(
        {
            "timestamp": "2026-12-11T00:00:10Z",
            "type": "event_msg",
            "payload": {
                "type": "error",
                "codex_error_info": "usage_limit_exceeded",
                "message": "You\u2019ve hit your usage limit. Try again later.",
            },
        }
    )
    (ev,) = CodexAdapter(root=_write(tmp_path, [_meta(), err])).load("abcdef01").limit_events
    assert ev.resets_at is None and ev.message.endswith("Try again later.")


def test_text_only_limit_is_detected_without_code(tmp_path):
    err = json.dumps(
        {
            "timestamp": "2026-12-11T00:00:10Z",
            "type": "event_msg",
            "payload": {
                "type": "error",
                "message": "You've hit your usage limit. Try again later.",
            },
        }
    )
    assert (
        len(CodexAdapter(root=_write(tmp_path, [_meta(), err])).load("abcdef01").limit_events) == 1
    )


def test_parse_reset_text_variants():
    now = datetime(2026, 12, 11, 8, 0, tzinfo=timezone.utc)
    assert parse_reset_text("Try again later.", now) is None
    assert parse_reset_text("blah", now) is None
    t = parse_reset_text("... Try again at 3:42 PM.", now)
    assert t is not None and (t.hour, t.minute) == (15, 42) and t >= now.astimezone()
    d = parse_reset_text("try again at Dec 7th, 2026 3:42 PM.", now)
    assert d is not None and (d.month, d.day, d.hour) == (12, 7, 15)


# ------------------------------------------------------------------ pure helpers


def test_strip_injected():
    assert strip_injected("<environment_context>\n<cwd>/x</cwd>\n</environment_context>") == ""
    assert strip_injected("<user_instructions>be nice</user_instructions>\nfix bug") == "fix bug"
    agents = "# AGENTS.md instructions for /x\n\n<INSTRUCTIONS>\nrules\n</INSTRUCTIONS>"
    assert strip_injected(agents) == ""
    assert strip_injected(agents + "\n<environment_context>x</environment_context>\nreal") == "real"
    assert strip_injected("# AGENTS.md instructions for /x\n\n<INSTRUCTIONS>\ncut off") == ""
    assert strip_injected("plain prompt mentioning <environment_context> tag") == (
        "plain prompt mentioning <environment_context> tag"
    )


@pytest.mark.parametrize(
    "cmd,expected",
    [
        ("pytest -x -q", True),
        ("python -m pytest tests/", True),
        ("cd app && uv run pytest -q 2>&1 | tail -5", True),
        (".venv/bin/pytest", True),
        ("FOO=1 npm test", True),
        ("npm run test:unit", True),
        ("cargo test --all", True),
        ("go test ./...", True),
        ("make check", True),
        ("python3 -m unittest discover", True),
        ("timeout 60 pnpm test", True),
        ("env | grep pytest", False),
        ("grep -rn pytest .", False),
        ("cat tests/test_parser.py", False),
        ("python -m pip install pytest", False),
        ("ls", False),
        ("echo 'unterminated", False),
    ],
)
def test_is_test_command(cmd, expected):
    assert is_test_command(cmd) is expected


def test_shell_reads():
    assert shell_reads("cat a.py b.py") == ["a.py", "b.py"]
    assert shell_reads("sed -n '1,40p' todo/parser.py") == ["todo/parser.py"]
    assert shell_reads("head -n 20 x.txt && ls") == ["x.txt"]
    assert shell_reads("rg foo | head -5") == []


def test_parse_patch_and_changes():
    patch = (
        "*** Begin Patch\n*** Add File: a.py\n+x\n*** Update File: b.py\n*** Move to: c.py\n"
        "@@\n-1\n+2\n*** Delete File: d.py\n*** End Patch"
    )
    assert parse_patch(patch) == [("a.py", "create"), ("c.py", "rename"), ("d.py", "delete")]
    assert parse_changes(
        {
            "/r/a.py": {"type": "add"},
            "/r/b.py": {"type": "update", "move_path": "/r/c.py"},
            "/r/d.py": {"type": "delete"},
            "/r/e.py": "junk",
        }
    ) == [("/r/a.py", "create"), ("/r/c.py", "rename"), ("/r/d.py", "delete"), ("/r/e.py", "edit")]
    assert parse_changes(None) == []


def test_decode_output_forms():
    assert decode_output(json.dumps({"output": "hi", "metadata": {"exit_code": 3}})) == ("hi", 3)
    assert decode_output("Process exited with code 2\nOutput:\nx")[1] == 2
    assert decode_output(
        [{"type": "input_text", "text": "a"}, {"type": "input_text", "text": "b"}]
    ) == ("a\nb", None)
    assert decode_output(None) == ("", None)
    assert decode_output("{not json") == ("{not json", None)
    assert decode_output('{"output": "x"')[0].startswith("{")


def test_summarize_test_output():
    assert summarize_test_output("== 1 failed, 14 passed in 0.41s ==") == (
        "1 failed, 14 passed in 0.41s",
        14,
        1,
    )
    assert summarize_test_output("3 passed, 2 errors in 1.0s")[1:] == (3, 2)
    assert summarize_test_output("Tests:       1 failed, 4 passed, 5 total")[1:] == (4, 1)
    assert summarize_test_output("test result: ok. 7 passed; 0 failed; 0 ignored")[1:] == (7, 0)
    assert summarize_test_output("Ran 5 tests in 0.1s\n\nFAILED (failures=2)")[1:] == (3, 2)
    assert summarize_test_output("Ran 5 tests in 0.1s\n\nOK")[1:] == (5, 0)
    assert summarize_test_output("ok  \tpkg\t0.2s")[1:] == (None, None)
    assert summarize_test_output("nothing here") == ("", None, None)


def test_misc_helpers():
    assert argv_to_text(["bash", "-lc", "pytest -x"]) == "pytest -x"
    assert argv_to_text(["git", "status", "a b"]) == "git status 'a b'"
    assert rel_path("/home/dev/acme-todo/todo/p.py", CWD) == "todo/p.py"
    assert rel_path("/etc/hosts", CWD) == "/etc/hosts" and rel_path("./a/../b.py", CWD) == "b.py"
    assert rel_path(CWD, CWD) == "."
    t = truncate_result("a" * 30_000 + "END")
    assert len(t) <= 20_000 and t.endswith("END") and truncate_result("short") == "short"


# ------------------------------------------------------------------ contract v1.1 follow-ups


def test_token_count_limit_uses_used_percent_field(base_adapter):
    s = base_adapter.load(BASE_ID)
    (ev,) = s.limit_events  # confirmed error keeps the percentage of the confirming snapshot
    assert ev.used_percent == 100.0
    assert "%" not in ev.message


def test_predicted_limit_message_has_no_percentage(tmp_path):
    root = _write(tmp_path, [_meta(), _token("2026-12-11T00:00:20Z", 100.0)])
    (ev,) = CodexAdapter(root=root).load("abcdef01").limit_events
    assert ev.used_percent == 100.0
    assert (
        ev.message == "Codex rate limit reached (five_hour window), resets at 2026-12-11T00:10:20Z"
    )


def test_error_without_snapshot_has_no_used_percent(tmp_path):
    err = json.dumps(
        {
            "timestamp": "2026-12-11T00:00:10Z",
            "type": "event_msg",
            "payload": {
                "type": "error",
                "codex_error_info": "usage_limit_exceeded",
                "message": "You\u2019ve hit your usage limit. Try again later.",
            },
        }
    )
    (ev,) = CodexAdapter(root=_write(tmp_path, [_meta(), err])).load("abcdef01").limit_events
    assert ev.used_percent is None


def test_list_ref_has_git_branch_and_model(base_adapter):
    refs = {r.session_id: r for r in base_adapter.list_sessions()}
    base = refs[BASE_ID]
    assert base.git_branch == "fix/due-date-tz" and base.model == "gpt-5-codex"
    resumed = refs[RESUMED_ID]
    # latest segment wins, same as load()
    assert resumed.git_branch == "fix/due-date-tz-2" and resumed.model == "gpt-5.1-codex"
    loaded = base_adapter.load(RESUMED_ID)
    assert (resumed.git_branch, resumed.model) == (loaded.git_branch, loaded.model)


def test_list_ref_branch_model_missing_is_none(tmp_path):
    d = tmp_path / "sessions" / "2026" / "12" / "11"
    d.mkdir(parents=True)
    sid = "abcdef01-2345-6789-abcd-ef0123456789"
    (d / f"rollout-2026-12-11T00-00-00-{sid}.jsonl").write_text(
        json.dumps(
            {
                "timestamp": "2026-12-11T00:00:00Z",
                "type": "session_meta",
                "payload": {"id": sid, "cwd": "/w", "git": "junk"},
            }
        )
        + "\n"
    )
    (ref,) = CodexAdapter(root=tmp_path / "sessions").list_sessions()
    assert ref.git_branch is None and ref.model is None and ref.cwd == "/w"


def _mtime_iso(path: Path) -> str:
    from datetime import datetime, timezone

    return (
        datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )


def test_empty_file_updated_at_falls_back_to_mtime(tmp_path):
    root = _write(tmp_path, [""])
    path = next(root.rglob("rollout-*.jsonl"))
    os.utime(path, (1_700_000_000, 1_700_000_000))
    s = CodexAdapter(root=root).load("abcdef01")
    assert s.updated_at == _mtime_iso(path) == "2023-11-14T22:13:20Z"
    assert any("no valid record" in w for w in s.warnings)
    (ref,) = CodexAdapter(root=root).list_sessions()
    assert ref.updated_at == s.updated_at


def test_garbage_only_file_falls_back_to_mtime(tmp_path):
    root = _write(tmp_path, ["not json", "[1]", ""])
    path = next(root.rglob("rollout-*.jsonl"))
    os.utime(path, (1_700_000_000, 1_700_000_000))
    s = CodexAdapter(root=root).load("abcdef01")
    (ref,) = CodexAdapter(root=root).list_sessions()
    assert s.updated_at == ref.updated_at == "2023-11-14T22:13:20Z"


def test_records_with_timestamps_do_not_use_mtime(tmp_path):
    root = _write(tmp_path, [_meta()])
    path = next(root.rglob("rollout-*.jsonl"))
    os.utime(path, (1_700_000_000, 1_700_000_000))
    s = CodexAdapter(root=root).load("abcdef01")
    (ref,) = CodexAdapter(root=root).list_sessions()
    assert s.updated_at == ref.updated_at == "2026-12-11T00:00:00Z"
    assert not any("no valid record" in w for w in s.warnings)


def test_large_file_listing_reads_head_and_tail(tmp_path, monkeypatch):
    """A file bigger than the head window: latest branch/model come from the tail."""
    import hop.adapters.codex as cx

    monkeypatch.setattr(cx, "_HEAD_BYTES", 4_000)
    monkeypatch.setattr(cx, "_TAIL_BYTES", 2_000)
    sid = "abcdef01-2345-6789-abcd-ef0123456789"
    filler = json.dumps(
        {
            "timestamp": "2026-12-11T00:00:05Z",
            "type": "event_msg",
            "payload": {"type": "agent_message", "message": "x" * 200},
        }
    )
    lines = [
        _meta_with_git(sid, "b1"),
        json.dumps(
            {
                "timestamp": "2026-12-11T00:00:01Z",
                "type": "turn_context",
                "payload": {"model": "m1"},
            }
        ),
        json.dumps(
            {
                "timestamp": "2026-12-11T00:00:02Z",
                "type": "event_msg",
                "payload": {"type": "user_message", "message": "hello there"},
            }
        ),
        *([filler] * 60),
        _meta_with_git(sid, "b2"),
        json.dumps(
            {
                "timestamp": "2026-12-11T00:00:09Z",
                "type": "turn_context",
                "payload": {"model": "m2"},
            }
        ),
    ]
    root = _write(tmp_path, lines)
    path = next(root.rglob("rollout-*.jsonl"))
    assert path.stat().st_size > 4_000
    (ref,) = CodexAdapter(root=root).list_sessions()
    assert ref.title == "hello there" and ref.cwd == "/w"
    assert ref.git_branch == "b2" and ref.model == "m2"
    assert ref.updated_at == "2026-12-11T00:00:09Z"
    s = CodexAdapter(root=root).load(sid)
    assert (s.git_branch, s.model) == ("b2", "m2")


def _meta_with_git(sid: str, branch: str) -> str:
    return json.dumps(
        {
            "timestamp": "2026-12-11T00:00:00Z",
            "type": "session_meta",
            "payload": {"id": sid, "cwd": "/w", "git": {"branch": branch}},
        }
    )


def test_large_file_tail_newest_segment_without_turn_context(tmp_path, monkeypatch):
    """Tail holds an older turn_context but the newest segment only has session_meta."""
    import hop.adapters.codex as cx

    monkeypatch.setattr(cx, "_HEAD_BYTES", 3_000)
    monkeypatch.setattr(cx, "_TAIL_BYTES", 3_000)
    sid = "abcdef01-2345-6789-abcd-ef0123456789"
    filler = json.dumps(
        {
            "timestamp": "2026-12-11T00:00:05Z",
            "type": "event_msg",
            "payload": {"type": "agent_message", "message": "x" * 200},
        }
    )
    lines = [
        _meta_with_git(sid, "b1"),
        json.dumps(
            {
                "timestamp": "2026-12-11T00:00:01Z",
                "type": "turn_context",
                "payload": {"model": "m1"},
            }
        ),
        *([filler] * 40),
        json.dumps(
            {
                "timestamp": "2026-12-11T00:00:06Z",
                "type": "turn_context",
                "payload": {"model": "m2"},
            }
        ),
        *([filler] * 6),
        _meta_with_git(sid, "b3"),
    ]
    root = _write(tmp_path, lines)
    (ref,) = CodexAdapter(root=root).list_sessions()
    assert ref.git_branch == "b3"


# ------------------------------------------------------------------ round 3: backward scans, usage


def _tc(ts: str | None, primary: object, secondary: object = None, pm: int = 300) -> str:
    rl: dict = {
        "primary": {"used_percent": primary, "window_minutes": pm, "resets_in_seconds": 600}
    }
    if secondary is not None:
        rl["secondary"] = {"used_percent": secondary, "window_minutes": 10080}
    rec: dict = {
        "type": "event_msg",
        "payload": {"type": "token_count", "info": None, "rate_limits": rl},
    }
    if ts is not None:
        rec["timestamp"] = ts
    return json.dumps(rec)


def _big_output(ts: str | None, size: int = 100_000) -> str:
    rec: dict = {
        "type": "response_item",
        "payload": {"type": "function_call_output", "call_id": "c", "output": "x" * size},
    }
    if ts is not None:
        rec["timestamp"] = ts
    return json.dumps(rec)


def test_list_updated_at_when_last_line_is_a_long_timestamped_record(tmp_path):
    root = _write(tmp_path, [_meta(), _big_output("2026-12-11T00:05:00Z", 100_000)])
    (ref,) = CodexAdapter(root=root).list_sessions()
    assert ref.updated_at == "2026-12-11T00:05:00Z"
    assert CodexAdapter(root=root).load("abcdef01").updated_at == ref.updated_at


def test_list_updated_at_skips_trailing_records_without_timestamp(tmp_path):
    root = _write(
        tmp_path,
        [
            _meta(),
            _tc("2026-12-11T00:04:00Z", 10.0),
            _big_output(None, 100_000),
            json.dumps({"type": "event_msg", "payload": {"type": "task_complete"}}),
        ],
    )
    (ref,) = CodexAdapter(root=root).list_sessions()
    assert ref.updated_at == "2026-12-11T00:04:00Z"


def test_list_updated_at_scans_back_across_many_blocks(tmp_path, monkeypatch):
    import hop.adapters.codex as cx

    monkeypatch.setattr(cx, "_TAIL_BYTES", 1_000)
    filler = json.dumps(
        {"type": "event_msg", "payload": {"type": "agent_message", "message": "y" * 300}}
    )
    root = _write(tmp_path, [_meta(), _tc("2026-12-11T00:03:00Z", 5.0), *([filler] * 40)])
    (ref,) = CodexAdapter(root=root).list_sessions()
    assert ref.updated_at == "2026-12-11T00:03:00Z"


def test_list_updated_at_numeric_epoch_timestamp(tmp_path):
    rec = json.dumps(
        {"timestamp": 1_765_411_200, "type": "event_msg", "payload": {"type": "task_complete"}}
    )
    root = _write(tmp_path, [_meta(), rec])
    (ref,) = CodexAdapter(root=root).list_sessions()
    assert ref.updated_at == "2025-12-11T00:00:00Z"


def test_list_branch_model_from_tail_behind_a_long_line(tmp_path, monkeypatch):
    """Newest segment's session_meta/turn_context sit before a >64 KiB line at the end of file."""
    import hop.adapters.codex as cx

    monkeypatch.setattr(cx, "_HEAD_BYTES", 2_000)
    monkeypatch.setattr(cx, "_TAIL_BYTES", 4_000)
    sid = "abcdef01-2345-6789-abcd-ef0123456789"
    filler = json.dumps(
        {
            "timestamp": "2026-12-11T00:00:05Z",
            "type": "event_msg",
            "payload": {"type": "agent_message", "message": "x" * 200},
        }
    )
    lines = [
        _meta_with_git(sid, "b1"),
        json.dumps(
            {
                "timestamp": "2026-12-11T00:00:01Z",
                "type": "turn_context",
                "payload": {"model": "m1"},
            }
        ),
        *([filler] * 30),
        _meta_with_git(sid, "b2"),
        json.dumps(
            {
                "timestamp": "2026-12-11T00:00:09Z",
                "type": "turn_context",
                "payload": {"model": "m2"},
            }
        ),
        _big_output("2026-12-11T00:10:00Z", 100_000),
    ]
    root = _write(tmp_path, lines)
    (ref,) = CodexAdapter(root=root).list_sessions()
    assert (ref.git_branch, ref.model) == ("b2", "m2")
    assert ref.updated_at == "2026-12-11T00:10:00Z"


def test_reverse_lines_matches_forward_split(tmp_path):
    import io
    import random

    from hop.adapters.codex import _reverse_lines

    rng = random.Random(7)
    for _ in range(300):
        lines = [
            bytes(rng.choice(b'abc{}\n"[') for _ in range(rng.randint(0, 30)))
            for _ in range(rng.randint(0, 10))
        ]
        data = b"\n".join(lines)
        if rng.random() < 0.5:
            data += b"\n"
        start = rng.randint(0, len(data))
        got = list(_reverse_lines(io.BytesIO(data), len(data), rng.randint(1, 25), start))
        offs, o = [], 0
        for ln in data.split(b"\n"):
            offs.append((o, ln))
            o += len(ln) + 1
        if data.endswith(b"\n"):
            offs = offs[:-1]
        assert got == [(o, ln) for o, ln in offs if o >= start][::-1]


# usage_percent / usage_window


def test_usage_reading_below_limit_is_recorded_without_limit_event(tmp_path):
    root = _write(tmp_path, [_meta(), _tc("2026-12-11T00:00:10Z", 42.5)])
    s = CodexAdapter(root=root).load("abcdef01")
    assert s.usage_percent == 42.5 and s.usage_window == "five_hour"
    assert s.limit_events == []


def test_usage_uses_newest_snapshot_and_binding_window(tmp_path):
    root = _write(
        tmp_path,
        [
            _meta(),
            _tc("2026-12-11T00:00:10Z", 90.0),
            _tc("2026-12-11T00:00:20Z", 20.0, secondary=70.0),
        ],
    )
    s = CodexAdapter(root=root).load("abcdef01")
    assert s.usage_percent == 70.0 and s.usage_window == "seven_day"


@pytest.mark.parametrize(
    "value,expected",
    [
        (150, 100.0),
        (1e9, 100.0),
        (-5, None),
        ("lots", None),
        (None, None),
        (True, None),
        (33.0, 33.0),
    ],
)
def test_usage_percent_is_clamped_or_dropped(tmp_path, value, expected):
    root = _write(tmp_path, [_meta(), _tc("2026-12-11T00:00:10Z", value)])
    s = CodexAdapter(root=root).load("abcdef01")
    assert s.usage_percent == expected
    assert s.usage_window == "five_hour"  # window still known when the reading is invalid


@pytest.mark.parametrize("value", [float("nan"), float("inf")])
def test_usage_percent_nan_inf(tmp_path, value):
    root = _write(tmp_path, [_meta(), _tc("2026-12-11T00:00:10Z", value)])
    assert CodexAdapter(root=root).load("abcdef01").usage_percent is None


@pytest.mark.parametrize("value,expected", [(150, 100.0), (1e9, 100.0), (100, 100.0)])
def test_limit_event_used_percent_clamped(tmp_path, value, expected):
    root = _write(tmp_path, [_meta(), _tc("2026-12-11T00:00:10Z", value)])
    (ev,) = CodexAdapter(root=root).load("abcdef01").limit_events
    assert ev.used_percent == expected


def test_invalid_percent_never_creates_limit_event(tmp_path):
    for value in (-1, "x", None, float("nan")):
        root = _write(
            tmp_path / str(value).replace("-", "n"), [_meta(), _tc("2026-12-11T00:00:10Z", value)]
        )
        s = CodexAdapter(root=root).load("abcdef01")
        assert s.limit_events == []


def test_error_confirmed_limit_keeps_100_percent(base_adapter):
    (ev,) = base_adapter.load(BASE_ID).limit_events
    assert ev.used_percent == 100.0


def test_resumed_fixture_usage_is_85(store):
    s = CodexAdapter(root=store).load(RESUMED_ID)
    assert s.usage_percent == 85.0 and s.usage_window == "five_hour" and s.limit_events == []


# ------------------------------------------------------------------ round 4: usage_at


def test_usage_at_normal_timestamp(tmp_path):
    root = _write(tmp_path, [_meta(), _tc("2026-12-11T00:00:10.250Z", 42.5)])
    s = CodexAdapter(root=root).load("abcdef01")
    assert s.usage_at == "2026-12-11T00:00:10.250Z" and s.usage_percent == 42.5


def test_usage_at_epoch_number_is_converted(tmp_path):
    root = _write(tmp_path, [_meta(), _tc(1_765_411_200, 42.5)])
    assert CodexAdapter(root=root).load("abcdef01").usage_at == "2025-12-11T00:00:00Z"


def test_usage_at_missing_timestamp_is_none(tmp_path):
    root = _write(tmp_path, [_meta(), _tc(None, 42.5)])
    s = CodexAdapter(root=root).load("abcdef01")
    assert s.usage_at is None and s.usage_percent == 42.5


def test_usage_at_invalid_timestamp_is_none(tmp_path):
    root = _write(tmp_path, [_meta(), _tc("not a time", 42.5)])
    assert CodexAdapter(root=root).load("abcdef01").usage_at is None


def test_usage_at_without_snapshot_is_none(tmp_path):
    root = _write(tmp_path, [_meta()])
    s = CodexAdapter(root=root).load("abcdef01")
    assert s.usage_at is None and s.usage_percent is None and s.usage_window is None


def test_usage_at_is_the_newest_snapshot(tmp_path):
    root = _write(
        tmp_path,
        [_meta(), _tc("2026-12-11T00:00:10Z", 90.0), _tc("2026-12-11T00:00:20Z", 20.0)],
    )
    s = CodexAdapter(root=root).load("abcdef01")
    assert s.usage_at == "2026-12-11T00:00:20Z" and s.usage_percent == 20.0


def test_resumed_session_usage_at_is_latest_snapshot(store):
    s = CodexAdapter(root=store).load(RESUMED_ID)
    assert s.usage_at == "2026-12-08T09:10:11.500Z" and s.usage_percent == 85.0


def test_shared_fixture_usage_at(base_adapter):
    s = base_adapter.load(BASE_ID)
    assert s.usage_at == "2026-12-07T01:14:52.000Z" and s.usage_percent == 100.0
