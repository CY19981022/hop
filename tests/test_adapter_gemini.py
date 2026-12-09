"""Gemini CLI adapter tests (OWNER: module D). Fixtures only; never touches the real $HOME."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

import pytest

from hop.adapters import SessionNotFound, get_adapter
from hop.adapters.gemini import GeminiAdapter, replay_jsonl
from hop.adapters.gemini_common import parse_retry_delay

CWD = Path("/home/dev/acme-todo")
LEGACY_ID = "8c3d1f2a-4b5e-4f60-8a71-92b3c4d5e6f7"
MODERN_ID = "d41e7b90-0c2a-4e1f-9d33-5a6b7c8d9e0f"
HASH = hashlib.sha256(b"/home/dev/acme-todo").hexdigest()


@pytest.fixture
def adapter(fixtures) -> GeminiAdapter:
    return GeminiAdapter(root=fixtures / "gemini" / "home" / ".gemini" / "tmp")


def _write_session(root: Path, project: str, name: str, lines: list[dict | str]) -> Path:
    chats = root / project / "chats"
    chats.mkdir(parents=True, exist_ok=True)
    f = chats / name
    f.write_text("\n".join(x if isinstance(x, str) else json.dumps(x) for x in lines) + "\n")
    return f


def _meta(sid: str, **kw) -> dict:
    return {
        "sessionId": sid,
        "projectHash": HASH,
        "startTime": "2026-01-01T00:00:00.000Z",
        "lastUpdated": "2026-01-01T00:00:05.000Z",
        "kind": "main",
        **kw,
    }


def _user(mid: str, text: str) -> dict:
    return {
        "id": mid,
        "timestamp": "2026-01-01T00:00:01.000Z",
        "type": "user",
        "content": [{"text": text}],
    }


def _gem(mid: str, text: str, **kw) -> dict:
    return {
        "id": mid,
        "timestamp": "2026-01-01T00:00:02.000Z",
        "type": "gemini",
        "content": text,
        **kw,
    }


# --------------------------------------------------------------------------- discovery


def test_registered_and_implemented():
    ad = get_adapter("gemini")
    assert isinstance(ad, GeminiAdapter) and ad.implemented


def test_detect(adapter, tmp_path):
    assert adapter.detect() is True
    assert GeminiAdapter(root=tmp_path / "missing").detect() is False
    (tmp_path / "empty").mkdir()
    assert GeminiAdapter(root=tmp_path / "empty").detect() is False  # empty root: not detected
    # a populated root without any chat log is not a Gemini session store
    (tmp_path / "bin").mkdir()
    assert GeminiAdapter(root=tmp_path).detect() is False
    _write_session(tmp_path, "p", "session-x-aaaaaaaa.jsonl", [_meta("aaaaaaaa-1")])
    assert GeminiAdapter(root=tmp_path).detect() is True


def test_default_root_honours_gemini_cli_home(monkeypatch, tmp_path):
    monkeypatch.setenv("GEMINI_CLI_HOME", str(tmp_path / "h"))
    assert GeminiAdapter().root == tmp_path / "h" / ".gemini" / "tmp"
    monkeypatch.delenv("GEMINI_CLI_HOME")
    monkeypatch.setenv("HOME", str(tmp_path / "u"))
    assert GeminiAdapter().root == tmp_path / "u" / ".gemini" / "tmp"


def test_list_sessions_newest_first(adapter):
    refs = adapter.list_sessions()
    assert [r.session_id for r in refs] == [MODERN_ID, LEGACY_ID]
    legacy = refs[1]
    assert legacy.cwd == "/home/dev/acme-todo"  # from .project_root
    assert legacy.title and legacy.title.startswith("The test test_parse_due_date")
    assert legacy.updated_at == "2026-12-07T01:14:55.000Z"
    assert legacy.path and legacy.path.endswith(".json")


def test_list_filters_by_cwd(adapter):
    assert len(adapter.list_sessions(CWD)) == 2
    assert adapter.list_sessions(Path("/home/dev/other")) == []


def test_cwd_from_projects_json_when_marker_missing(fixtures, tmp_path):
    shutil.copytree(fixtures / "gemini" / "home", tmp_path / "home")
    root = tmp_path / "home" / ".gemini" / "tmp"
    proj = next(root.iterdir())
    (proj / ".project_root").unlink()
    proj.rename(root / "acme-todo")  # slug named in projects.json
    ad = GeminiAdapter(root=root)
    assert {r.cwd for r in ad.list_sessions()} == {"/home/dev/acme-todo"}
    assert ad.load(LEGACY_ID).cwd == "/home/dev/acme-todo"


def test_cwd_filter_by_project_hash_without_mapping(fixtures, tmp_path):
    shutil.copytree(fixtures / "gemini" / "home", tmp_path / "home")
    root = tmp_path / "home" / ".gemini" / "tmp"
    (root / HASH / ".project_root").unlink()
    (tmp_path / "home" / ".gemini" / "projects.json").unlink()
    ad = GeminiAdapter(root=root)
    assert {r.cwd for r in ad.list_sessions()} == {None}
    refs = ad.list_sessions(CWD)  # sha256(cwd) == projectHash
    assert len(refs) == 2 and {r.cwd for r in refs} == {str(CWD)}
    assert ad.list_sessions(Path("/nope")) == []


# --------------------------------------------------------------------------- legacy .json


def test_load_legacy_session(adapter):
    s = adapter.load(LEGACY_ID)
    assert s.agent == "gemini" and s.session_id == LEGACY_ID
    assert s.cwd == "/home/dev/acme-todo"
    assert s.model == "gemini-2.5-pro"
    assert s.started_at == "2026-12-07T01:14:22.000Z"
    assert s.warnings == []
    first = s.messages[0]
    assert first.role == "user" and first.text.startswith("The test test_parse_due_date")
    # thinking message precedes the assistant message that owns the tool call
    assert [m.kind for m in s.messages[:3]] == ["message", "thinking", "message"]
    shell = s.messages[2].tool_calls[0]
    assert shell.name == "run_shell_command" and shell.exit_code == 1
    assert shell.arguments["command"] == "pytest -x -q"
    assert "1 failed, 14 passed" in (shell.result or "")


def test_legacy_test_runs_files_and_limit(adapter):
    s = adapter.load(LEGACY_ID)
    assert len(s.test_runs) == 2
    for tr in s.test_runs:
        assert tr.command == "pytest -x -q" and tr.exit_code == 1
        assert (tr.passed, tr.failed) == (14, 1)
        assert tr.summary.startswith("1 failed, 14 passed")
        assert "=== short test summary info" in tr.output_tail
    edits = [(f.path, f.action) for f in s.files_touched]
    assert ("todo/parser.py", "edit") in edits  # absolute path made repo-relative
    (lim,) = s.limit_events
    assert lim.agent == "gemini" and "exhausted your capacity" in lim.message
    assert lim.timestamp == "2026-12-07T01:14:55.000Z"
    assert lim.resets_at == "2026-12-07T04:27:00.000Z"  # +3h12m5s
    assert s.messages[-1].kind == "limit" and s.messages[-1].role == "system"


def test_env_dump_output_kept_verbatim_for_redaction_layer(adapter):
    s = adapter.load(LEGACY_ID)
    blob = " ".join(tc.result or "" for m in s.messages for tc in m.tool_calls)
    assert "AKIAIOSFODNN7EXAMPLE" in blob  # adapters never redact


# --------------------------------------------------------------------------- modern .jsonl


def test_modern_jsonl_rewind_and_patch(adapter):
    s = adapter.load(MODERN_ID)
    assert [m.id for m in s.messages] == ["gm-b1", "gm-b2"]  # gm-b3 was rewound away
    assert all("--quiet" not in m.text for m in s.messages)
    result = s.messages[1].tool_calls[0].result
    assert result == "import argparse\n# (patched result)"
    assert s.updated_at == "2026-12-07T02:30:40.000Z"  # $set merged
    assert [(f.path, f.action) for f in s.files_touched] == [("todo/cli.py", "read")]
    assert s.title == "Add a --json flag to `acme-todo list`."


def test_session_id_prefix_and_not_found(adapter):
    assert adapter.load("d41e7b90").session_id == MODERN_ID
    assert adapter.load("8c3d").session_id == LEGACY_ID
    with pytest.raises(SessionNotFound):
        adapter.load("zzzz")
    with pytest.raises(SessionNotFound):
        adapter.load("")


def test_ambiguous_prefix(tmp_path):
    for i, sid in enumerate(("abcd1111-0000", "abcd2222-0000")):
        _write_session(tmp_path, "p", f"session-{i}.jsonl", [_meta(sid), _user(f"u{i}", "hi")])
    ad = GeminiAdapter(root=tmp_path)
    with pytest.raises(SessionNotFound, match="ambiguous"):
        ad.load("abcd")
    assert ad.load("abcd1111-0000").session_id == "abcd1111-0000"


# --------------------------------------------------------------------------- replay rules


def _replay(*records: dict | str):
    return replay_jsonl([r if isinstance(r, str) else json.dumps(r) for r in records])


def test_replace_by_id_keeps_position():
    _, msgs, _ = _replay(_meta("s"), _user("a", "one"), _gem("b", "two"), _user("a", "ONE"))
    assert [(m["id"], m["content"]) for m in msgs] == [
        ("a", [{"text": "ONE"}]),
        ("b", "two"),
    ]


def test_rewind_removes_target_and_everything_after():
    _, msgs, _ = _replay(
        _meta("s"), _user("a", "1"), _user("b", "2"), _user("c", "3"), {"$rewindTo": "b"}
    )
    assert [m["id"] for m in msgs] == ["a"]
    # new messages after a rewind are kept
    _, msgs, _ = _replay(_user("a", "1"), _user("b", "2"), {"$rewindTo": "b"}, _user("d", "4"))
    assert [m["id"] for m in msgs] == ["a", "d"]


def test_rewind_to_unknown_id_clears_everything():
    _, msgs, _ = _replay(_user("a", "1"), {"$rewindTo": "nope"})
    assert msgs == []


def test_set_messages_replaces_and_merges_metadata():
    meta, msgs, _ = _replay(
        _meta("s"),
        _user("a", "1"),
        {"$set": {"messages": [_user("z", "9")], "summary": "S", "lastUpdated": "L"}},
    )
    assert [m["id"] for m in msgs] == ["z"]
    assert meta["summary"] == "S" and meta["lastUpdated"] == "L" and "messages" not in meta


def test_patch_variants_updates_remove_order():
    _, msgs, _ = _replay(
        _user("a", "1"),
        _gem("b", "2"),
        _user("c", "3"),
        {"$patch": {"updates": [{"id": "a", "content": "patched"}]}},
        {"$patch": {"removeIds": ["b"]}},
        {"$patch": {"orderIds": ["c", "a"]}},
        {"$patch": {"id": "ghost", "content": "x"}},  # unknown id: ignored
    )
    assert [(m["id"], m["content"]) for m in msgs] == [("c", [{"text": "3"}]), ("a", "patched")]


def test_unparsable_and_unknown_records_do_not_raise():
    meta, msgs, warns = _replay(
        _meta("s"), _user("a", "1"), "[1, 2]", {"weird": True}, '{"id": "b", "type": "us'
    )
    assert [m["id"] for m in msgs] == ["a"]
    assert meta["sessionId"] == "s"
    assert len(warns) == 3


# --------------------------------------------------------------------------- robustness


def test_truncated_last_line_still_loads(tmp_path):
    f = _write_session(
        tmp_path,
        "p",
        "session-t-11111111.jsonl",
        [_meta("11111111-aaaa"), _user("a", "hello"), '{"id": "b", "type": "gemini", "con'],
    )
    s = GeminiAdapter(root=tmp_path).load("11111111-aaaa")
    assert [m.text for m in s.messages] == ["hello"]
    assert any("unparsable" in w for w in s.warnings)
    assert os.path.exists(f)


def test_corrupt_legacy_json_is_skipped_not_raised(tmp_path):
    _write_session(tmp_path, "p", "session-bad-22222222.json", ["{not json"])
    _write_session(
        tmp_path, "p", "session-ok-33333333.jsonl", [_meta("33333333-x"), _user("a", "hi")]
    )
    ad = GeminiAdapter(root=tmp_path)
    assert [r.session_id for r in ad.list_sessions()] == ["33333333-x"]
    with pytest.raises(SessionNotFound):
        ad.load("22222222")


def test_unknown_message_type_and_odd_shapes(tmp_path):
    odd_tool = {"id": "t1", "name": "run_shell_command", "args": "ls", "result": "plain text"}
    _write_session(
        tmp_path,
        "p",
        "session-o-44444444.jsonl",
        [
            _meta("44444444-x"),
            _user("u", "go"),
            {"id": "q", "type": "hologram", "content": "?"},
            {"id": "i", "type": "info", "content": "Request cancelled."},
            _gem("g", "", toolCalls=[odd_tool, "garbage", {"name": "read_file", "args": None}]),
        ],
    )
    s = GeminiAdapter(root=tmp_path).load("44444444-x")
    assert any("hologram" in w for w in s.warnings)
    assert s.messages[1].role == "system" and s.messages[1].text == "Request cancelled."
    calls = s.messages[2].tool_calls
    assert calls[0].arguments == {"value": "ls"} and calls[0].result == "plain text"
    assert calls[1].arguments == {}


def test_tool_result_truncated_to_20k(tmp_path):
    big = "x" * 100_000
    tc = {
        "id": "t",
        "name": "read_file",
        "args": {"file_path": "/a/b.py"},
        "result": [{"functionResponse": {"response": {"output": big}}}],
    }
    _write_session(
        tmp_path,
        "p",
        "session-b-55555555.jsonl",
        [_meta("55555555-x"), _gem("g", "", toolCalls=[tc])],
    )
    s = GeminiAdapter(root=tmp_path).load("55555555")
    assert len(s.messages[0].tool_calls[0].result or "") <= 20_000


def test_write_file_create_vs_overwrite_and_failed_calls_ignored(tmp_path):
    def call(i, name, args, out, status="success"):
        return {
            "id": i,
            "name": name,
            "args": args,
            "status": status,
            "result": [{"functionResponse": {"response": {"output": out}}}],
        }

    calls = [
        call(
            "1",
            "write_file",
            {"file_path": "/r/new.py"},
            "Successfully created and wrote to new file",
        ),
        call(
            "2", "write_file", {"file_path": "/r/old.py"}, "Successfully overwrote file: /r/old.py"
        ),
        call("3", "replace", {"file_path": "/r/bad.py"}, "boom", status="error"),
        call(
            "4", "run_shell_command", {"command": "rm /r/gone.py"}, "Output: (none)\nExit Code: 0"
        ),
        call("5", "read_many_files", {"paths": ["/r/a.py", "src/**/*.ts"]}, "..."),
    ]
    _write_session(
        tmp_path,
        "p",
        "session-w-66666666.jsonl",
        [_meta("66666666-x"), _gem("g", "", toolCalls=calls)],
    )
    (tmp_path / "p" / ".project_root").write_text("/r")
    s = GeminiAdapter(root=tmp_path).load("66666666")
    got = {(f.path, f.action) for f in s.files_touched}
    assert got == {
        ("new.py", "create"),
        ("old.py", "edit"),
        ("gone.py", "delete"),
        ("a.py", "read"),
    }
    assert s.messages[0].tool_calls[2].is_error is True


def test_limit_text_variants(tmp_path):
    errs = [
        {
            "id": "e1",
            "timestamp": "2026-01-01T10:00:00.000Z",
            "type": "error",
            "content": "You have exhausted your daily quota on this model.",
        },
        {
            "id": "e2",
            "timestamp": "2026-01-01T10:00:00.000Z",
            "type": "error",
            "content": "Quota exceeded. Please retry in 41.5s",
        },
        {"id": "e3", "type": "error", "content": "Some other failure"},
    ]
    _write_session(tmp_path, "p", "session-l-77777777.jsonl", [_meta("77777777-x"), *errs])
    s = GeminiAdapter(root=tmp_path).load("77777777")
    assert [m.kind for m in s.messages] == ["limit", "limit", "error"]
    assert s.limit_events[0].window == "daily"
    assert s.limit_events[1].resets_at == "2026-01-01T10:00:41.500Z"
    assert len(s.limit_events) == 2


def test_duplicate_legacy_and_jsonl_prefers_newest(tmp_path):
    old = _write_session(tmp_path, "p", "session-d-88888888.json", ["{}"])
    old.write_text(json.dumps({**_meta("88888888-x"), "messages": [_user("a", "from legacy")]}))
    new = _write_session(
        tmp_path, "p", "session-d-88888888.jsonl", [_meta("88888888-x"), _user("a", "from jsonl")]
    )
    os.utime(old, (1, 1))
    os.utime(new, (2_000_000_000, 2_000_000_000))
    ad = GeminiAdapter(root=tmp_path)
    assert len(ad.list_sessions()) == 1
    assert ad.load("88888888").messages[0].text == "from jsonl"


def test_subagent_sessions_hidden_from_list_but_loadable(tmp_path):
    _write_session(
        tmp_path, "p", "session-m-99999999.jsonl", [_meta("99999999-m"), _user("a", "hi")]
    )
    sub = tmp_path / "p" / "chats" / "99999999-m"
    sub.mkdir()
    (sub / "sub-1.jsonl").write_text(
        "\n".join(json.dumps(x) for x in [_meta("sub-1", kind="subagent"), _user("s", "sub task")])
    )
    ad = GeminiAdapter(root=tmp_path)
    assert [r.session_id for r in ad.list_sessions()] == ["99999999-m"]
    assert ad.load("sub-1").messages[0].text == "sub task"


def test_metadata_only_sessions_not_listed(tmp_path):
    _write_session(tmp_path, "p", "session-e-aaaaaaaa.jsonl", [_meta("aaaaaaaa-e")])
    assert GeminiAdapter(root=tmp_path).list_sessions() == []


def test_adapter_is_read_only(adapter, fixtures):
    root = fixtures / "gemini"
    before = {p: p.stat().st_mtime_ns for p in root.rglob("*") if p.is_file()}
    adapter.list_sessions()
    adapter.load(LEGACY_ID)
    adapter.load(MODERN_ID)
    assert before == {p: p.stat().st_mtime_ns for p in root.rglob("*") if p.is_file()}


@pytest.mark.parametrize(
    ("text", "seconds"),
    [
        ("Your quota will reset after 3h12m5s.", 3 * 3600 + 12 * 60 + 5),
        ("Please retry in 41.5s", 41.5),
        ("resets in 2 hours", 7200),
        ("reset after 45m", 2700),
        ("no delay here", None),
    ],
)
def test_parse_retry_delay(text, seconds):
    d = parse_retry_delay(text)
    assert (d.total_seconds() if d else None) == seconds
