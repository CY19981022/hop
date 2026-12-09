"""OpenCode adapter tests (OWNER: module D). Fixtures only; never touches the real $HOME."""

from __future__ import annotations

import dataclasses
import json
import shutil
import sqlite3
import sys
from pathlib import Path

import pytest

from hop.adapters import SessionNotFound, get_adapter
from hop.adapters.opencode import OpenCodeAdapter

CWD = Path("/home/dev/acme-todo")
SID = "ses_5f3a1c0d8ffeQ1x2y3z4w5v6u7"
T0 = 1_796_000_000_000


@pytest.fixture
def legacy_root(fixtures) -> Path:
    return fixtures / "opencode" / "home" / ".local" / "share" / "opencode"


@pytest.fixture
def db_root(fixtures, tmp_path) -> Path:
    sys.path.insert(0, str(fixtures / "opencode"))
    try:
        from build_db import build_db
    finally:
        sys.path.pop(0)
    root = tmp_path / "opencode"
    build_db(root)
    return root


def _capture_db(root: Path, capture: dict, *, extra_tables: bool = True) -> Path:
    """Rebuild a SQLite db from a real capture (rows of session/message/part) in ``root``."""
    root.mkdir(parents=True, exist_ok=True)
    db = root / "opencode.db"
    con = sqlite3.connect(db)
    for table in ("session", "message", "part"):
        rows = capture[table]
        cols = list(rows[0])
        con.execute(f"CREATE TABLE {table} ({', '.join(cols)})")
        for r in rows:
            vals = [json.dumps(v) if isinstance(v, (dict, list)) else v for v in r.values()]
            con.execute(f"INSERT INTO {table} VALUES ({','.join('?' * len(cols))})", vals)
    if extra_tables:
        con.execute("CREATE TABLE credential (id, secret)")
        con.execute("INSERT INTO credential VALUES ('c1', 'sk-not-a-real-secret')")
    con.commit()
    con.close()
    return db


def _synthetic_db(root: Path, messages: list[tuple[dict, list[dict]]], **session) -> Path:
    """Minimal db: one session ``ses_syn`` whose messages carry the given parts."""
    root.mkdir(parents=True, exist_ok=True)
    db = root / "opencode.db"
    con = sqlite3.connect(db)
    con.execute(
        "CREATE TABLE session (id, project_id, parent_id, directory, title, version,"
        " time_created, time_updated)"
    )
    con.execute("CREATE TABLE message (id, session_id, time_created, time_updated, data)")
    con.execute("CREATE TABLE part (id, message_id, session_id, time_created, time_updated, data)")
    s = {"id": "ses_syn", "directory": "/r", "title": "T", "version": "1.0", **session}
    con.execute(
        "INSERT INTO session VALUES (?,?,?,?,?,?,?,?)",
        (s["id"], "p", s.get("parent_id"), s["directory"], s["title"], s["version"], T0, T0 + 5000),
    )
    for i, (msg, parts) in enumerate(messages):
        mid = f"msg_{i:03d}"
        con.execute(
            "INSERT INTO message VALUES (?,?,?,?,?)",
            (mid, s["id"], T0 + i * 1000, T0, json.dumps(msg)),
        )
        for j, p in enumerate(parts):
            con.execute(
                "INSERT INTO part VALUES (?,?,?,?,?,?)",
                (f"prt_{i:03d}_{j:03d}", mid, s["id"], T0 + i * 1000 + j, T0, json.dumps(p)),
            )
    con.commit()
    con.close()
    return db


def _asst(**kw) -> dict:
    return {"role": "assistant", "modelID": "m1", "time": {"created": T0 + 1000}, **kw}


def _tool(tool: str, inp: dict, output: str = "ok", status: str = "completed", **meta) -> dict:
    state = {"status": status, "input": inp, "metadata": meta, "time": {"start": T0 + 2000}}
    state["error" if status == "error" else "output"] = output
    return {"type": "tool", "tool": tool, "callID": f"call_{tool}", "state": state}


# --------------------------------------------------------------------------- basics / detect


def test_registered_and_implemented():
    ad = get_adapter("opencode")
    assert isinstance(ad, OpenCodeAdapter) and ad.implemented


def test_default_root_honours_xdg(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "d"))
    assert OpenCodeAdapter().root == tmp_path / "d" / "opencode"
    monkeypatch.delenv("XDG_DATA_HOME")
    monkeypatch.setenv("HOME", str(tmp_path / "u"))
    assert OpenCodeAdapter().root == tmp_path / "u" / ".local" / "share" / "opencode"


def test_detect_fixture_stores(legacy_root, db_root, tmp_path):
    assert OpenCodeAdapter(root=legacy_root).detect() is True
    assert OpenCodeAdapter(root=db_root).detect() is True
    assert OpenCodeAdapter(root=tmp_path / "missing").detect() is False
    (tmp_path / "empty").mkdir()
    assert OpenCodeAdapter(root=tmp_path / "empty").detect() is False  # empty root: not detected


def test_detect_not_fooled_by_empty_log_and_repos_dirs(tmp_path):
    (tmp_path / "log").mkdir()
    (tmp_path / "repos").mkdir()
    assert OpenCodeAdapter(root=tmp_path).detect() is False
    (tmp_path / "storage").mkdir()  # empty storage tree: still no session
    assert OpenCodeAdapter(root=tmp_path).detect() is False
    (tmp_path / "opencode.db").write_bytes(b"")  # empty db file created by a --version run
    assert OpenCodeAdapter(root=tmp_path).detect() is False


def test_detect_db_without_sessions_is_false(tmp_path):
    (tmp_path / "log").mkdir()
    con = sqlite3.connect(tmp_path / "opencode.db")
    con.execute("CREATE TABLE session (id, directory)")
    con.commit()
    con.close()
    assert OpenCodeAdapter(root=tmp_path).detect() is False


def test_detect_ignores_garbage_db(tmp_path):
    (tmp_path / "log").mkdir()
    (tmp_path / "opencode.db").write_bytes(b"this is not sqlite" * 50)
    ad = OpenCodeAdapter(root=tmp_path)
    assert ad.detect() is False
    assert ad.list_sessions() == []
    with pytest.raises(SessionNotFound):
        ad.load("ses_x")


# --------------------------------------------------------------------------- shared scenario


def _scenario_asserts(s):
    assert s.agent == "opencode" and s.session_id == SID
    assert s.cwd == "/home/dev/acme-todo"
    assert s.title == "Fix due-date timezone parsing"
    assert s.agent_version == "1.19.6" and s.model == "claude-sonnet-4-5"
    assert s.started_at == "2026-11-30T00:54:22.000Z" and s.updated_at == "2026-11-30T00:54:55.000Z"
    assert s.messages[0].role == "user" and s.messages[0].text.startswith(
        "The test test_parse_due_date"
    )
    assert s.warnings == []
    assert len(s.test_runs) == 2
    for tr in s.test_runs:
        assert (tr.command, tr.exit_code, tr.passed, tr.failed) == ("pytest -x -q", 1, 14, 1)
        assert tr.summary.startswith("1 failed, 14 passed")
    assert [(f.path, f.action) for f in s.files_touched] == [("todo/parser.py", "edit")]
    (lim,) = s.limit_events
    assert lim.agent == "opencode" and "usage limit" in lim.message
    assert s.messages[-1].kind == "limit" and s.messages[-1].role == "system"
    bash = [tc for m in s.messages for tc in m.tool_calls if tc.name == "bash"]
    assert [tc.exit_code for tc in bash] == [1, 1, 1] and bash[0].id == "call_oc1"
    assert "AKIAIOSFODNN7EXAMPLE" in (bash[2].result or "")  # no redaction in adapters


def test_legacy_tree_scenario(legacy_root):
    ad = OpenCodeAdapter(root=legacy_root)
    (ref,) = ad.list_sessions()
    assert (ref.session_id, ref.cwd, ref.title) == (
        SID,
        "/home/dev/acme-todo",
        "Fix due-date timezone parsing",
    )
    assert ref.updated_at == "2026-11-30T00:54:55.000Z"
    _scenario_asserts(ad.load(SID))


def test_sqlite_scenario(db_root):
    ad = OpenCodeAdapter(root=db_root)
    (ref,) = ad.list_sessions()
    assert ref.path and ref.path.endswith("opencode.db")
    _scenario_asserts(ad.load(SID))


def test_legacy_and_sqlite_give_same_normalised_session(legacy_root, db_root):
    a = dataclasses.asdict(OpenCodeAdapter(root=legacy_root).load(SID))
    b = dataclasses.asdict(OpenCodeAdapter(root=db_root).load(SID))
    a.pop("source_path"), b.pop("source_path")
    assert a == b


def test_list_filters_by_cwd(legacy_root):
    ad = OpenCodeAdapter(root=legacy_root)
    assert len(ad.list_sessions(CWD)) == 1
    assert ad.list_sessions(Path("/home/dev/other")) == []


def test_prefix_and_not_found(db_root):
    ad = OpenCodeAdapter(root=db_root)
    assert ad.load(SID[:12]).session_id == SID
    for bad in ("ses_nope", ""):
        with pytest.raises(SessionNotFound):
            ad.load(bad)


# --------------------------------------------------------------------------- db + legacy together


def test_db_wins_and_sessions_are_deduplicated(fixtures, legacy_root, tmp_path):
    root = tmp_path / "opencode"
    shutil.copytree(legacy_root, root)
    sys.path.insert(0, str(fixtures / "opencode"))
    try:
        from build_db import build_db
    finally:
        sys.path.pop(0)
    db = build_db(root)
    con = sqlite3.connect(db)
    con.execute("UPDATE session SET title = 'from db'")
    con.commit()
    con.close()
    # a second session that only exists in the legacy tree must still be listed
    sdir = root / "storage" / "session" / "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"
    (sdir / "ses_legacyonly.json").write_text(
        json.dumps(
            {
                "id": "ses_legacyonly",
                "directory": "/old",
                "title": "old one",
                "version": "0.1",
                "time": {"created": 1, "updated": 2},
            }
        )
    )
    ad = OpenCodeAdapter(root=root)
    refs = ad.list_sessions()
    assert [r.session_id for r in refs] == [SID, "ses_legacyonly"]
    assert refs[0].title == "from db"
    assert ad.load(SID).title == "from db" and len(ad.load(SID).messages) == 4
    assert ad.load("ses_legacyonly").messages == []


def test_opencode_db_env_override_and_channel_db(db_root, tmp_path, monkeypatch):
    alt = tmp_path / "elsewhere.db"
    shutil.copy(db_root / "opencode.db", alt)
    (db_root / "opencode.db").unlink()
    ad = OpenCodeAdapter(root=db_root)
    assert ad.list_sessions() == []
    monkeypatch.setenv("OPENCODE_DB", str(alt))
    assert [r.session_id for r in ad.list_sessions()] == [SID]
    monkeypatch.delenv("OPENCODE_DB")
    shutil.copy(alt, db_root / "opencode-dev.db")  # release-channel database
    assert [r.session_id for r in ad.list_sessions()] == [SID]


# --------------------------------------------------------------------------- real captures


def test_real_capture_hi(fixtures, tmp_path):
    cap = json.loads((fixtures / "opencode" / "real_capture_1.19.6.json").read_text())
    root = tmp_path / "oc"
    _capture_db(root, cap)
    s = OpenCodeAdapter(root=root).load("ses_da9b")
    assert [(m.role, m.text) for m in s.messages] == [("user", '"say hi"'), ("assistant", "hi")]
    assert s.cwd == "/workspace" and s.model == "big-pickle" and s.agent_version == "1.19.6"
    assert s.started_at == "2026-12-08T15:34:47.863Z"
    assert s.messages[1].model == "big-pickle" and s.warnings == []


def test_real_capture_with_tools(fixtures, tmp_path):
    cap = json.loads((fixtures / "opencode" / "real_capture_tools_1.19.6.json").read_text())
    root = tmp_path / "oc"
    _capture_db(root, cap)
    ad = OpenCodeAdapter(root=root)
    assert len(ad.list_sessions()) == 2
    assert [r.session_id for r in ad.list_sessions(Path("/tmp/hop-d-oc/work"))] == [
        r.session_id for r in ad.list_sessions()
    ]
    loaded = [ad.load(r.session_id) for r in ad.list_sessions()]
    first = next(
        x for x in loaded if any(tc.name == "read" for m in x.messages for tc in m.tool_calls)
    )
    calls = [tc for m in first.messages for tc in m.tool_calls]
    assert [tc.name for tc in calls] == ["bash", "read", "bash"]
    assert calls[0].exit_code == 0 and calls[0].result == "hello-hop\n"
    assert calls[1].is_error and calls[1].result == "File not found: /tmp/hop-d-oc/work/note.txt"
    assert first.files_touched == []  # the failed read is not a touch
    second = next(x for x in loaded if x is not first)
    got = [(f.path, f.action) for f in second.files_touched]
    assert got == [("hello.py", "create"), ("hello.py", "edit")]  # metadata.exists is False
    assert second.warnings == []


def test_adapter_never_queries_credential_tables_and_is_read_only(fixtures, tmp_path, monkeypatch):
    cap = json.loads((fixtures / "opencode" / "real_capture_tools_1.19.6.json").read_text())
    root = tmp_path / "oc"
    db = _capture_db(root, cap)
    before = db.stat().st_mtime_ns
    statements: list[str] = []
    real_connect = sqlite3.connect

    def spying_connect(*a, **kw):
        con = real_connect(*a, **kw)
        con.set_trace_callback(statements.append)
        return con

    monkeypatch.setattr(sqlite3, "connect", spying_connect)
    ad = OpenCodeAdapter(root=root)
    ad.detect()
    for r in ad.list_sessions():
        ad.load(r.session_id)
    sql = " ".join(statements).lower()
    assert statements and "credential" not in sql and "account" not in sql
    assert not any(w in sql for w in ("insert", "update ", "delete ", "create ", "drop "))
    assert db.stat().st_mtime_ns == before
    assert sorted(p.name for p in root.iterdir()) == ["opencode.db"]  # no -wal/-journal created


def test_wal_mode_database_with_live_writer(tmp_path):
    root = tmp_path / "oc"
    db = _synthetic_db(
        root, [({"role": "user", "time": {"created": T0}}, [{"type": "text", "text": "hi"}])]
    )
    writer = sqlite3.connect(db)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("UPDATE session SET title = 'wal title'")
    writer.commit()  # lives in the -wal file until checkpoint
    try:
        assert (root / "opencode.db-wal").exists()
        (ref,) = OpenCodeAdapter(root=root).list_sessions()
        assert ref.title == "wal title"
        assert OpenCodeAdapter(root=root).load("ses_syn").messages[0].text == "hi"
    finally:
        writer.close()


# --------------------------------------------------------------------------- conversion details


def test_user_and_assistant_part_handling(tmp_path):
    root = tmp_path / "oc"
    _synthetic_db(
        root,
        [
            (
                {
                    "role": "user",
                    "time": {"created": T0},
                    "model": {"providerID": "p", "modelID": "um"},
                },
                [
                    {"type": "text", "text": "do it"},
                    {"type": "text", "text": "ignored", "ignored": True},
                    {"type": "file", "filename": "spec.md", "mime": "text/markdown"},
                ],
            ),
            (
                _asst(),
                [
                    {"type": "step-start"},
                    {"type": "reasoning", "text": "think hard", "time": {"start": T0 + 1500}},
                    {"type": "text", "text": "ok"},
                    {"type": "subtask", "description": "explore repo", "prompt": "..."},
                    {"type": "patch", "hash": "abc", "files": ["/r/pkg/a.py"]},
                    {"type": "hologram", "x": 1},
                    {"type": "step-finish", "reason": "stop"},
                ],
            ),
            ({"role": "alien"}, []),
            (_asst(summary=True), [{"type": "text", "text": "summary of the past"}]),
        ],
    )
    s = OpenCodeAdapter(root=tmp_path / "oc").load("ses_syn")
    assert s.messages[0].text == "do it\n[attached file: spec.md]"
    assert [(m.role, m.kind) for m in s.messages] == [
        ("user", "message"),
        ("assistant", "thinking"),
        ("assistant", "message"),
        ("assistant", "summary"),
    ]
    assert s.messages[2].text == "ok\n[subtask: explore repo]"
    assert [(f.path, f.action) for f in s.files_touched] == [("pkg/a.py", "edit")]
    assert any("hologram" in w for w in s.warnings) and any("alien" in w for w in s.warnings)


def test_tool_vocabulary_and_file_effects(tmp_path):
    patch = "*** Begin Patch\n*** Add File: new.py\n+x\n*** Update File: a.py\n*** Move to: b.py\n*** Delete File: c.py\n*** End Patch"
    _synthetic_db(
        tmp_path / "oc",
        [
            (
                _asst(),
                [
                    _tool("read", {"filePath": "/r/in.py"}),
                    _tool("write", {"filePath": "/r/fresh.py"}, exists=False),
                    _tool("write", {"filePath": "/r/old.py"}, exists=True),
                    _tool("multiedit", {"filePath": "/r/m.py"}),
                    _tool("edit", {"filePath": "/r/bad.py"}, "no match", status="error"),
                    _tool("bash", {"command": "rm /r/dead.py && touch /r/live.py"}, exit=0),
                    _tool("apply_patch", {"patchText": patch}),
                    _tool("glob", {"pattern": "*.py"}),
                ],
            )
        ],
    )
    s = OpenCodeAdapter(root=tmp_path / "oc").load("ses_syn")
    got = {(f.path, f.action) for f in s.files_touched}
    assert got == {
        ("in.py", "read"),
        ("fresh.py", "create"),
        ("old.py", "edit"),
        ("m.py", "edit"),
        ("dead.py", "delete"),
        ("live.py", "create"),
        ("new.py", "create"),
        ("a.py", "edit"),
        ("b.py", "rename"),
        ("c.py", "delete"),
    }


def test_apply_patch_metadata_files_preferred(tmp_path):
    files = [{"filePath": "/r/x.py", "type": "update"}, {"filePath": "/r/y.py", "type": "add"}]
    _synthetic_db(
        tmp_path / "oc",
        [(_asst(), [_tool("apply_patch", {"patchText": "garbage"}, files=files)])],
    )
    s = OpenCodeAdapter(root=tmp_path / "oc").load("ses_syn")
    assert [(f.path, f.action) for f in s.files_touched] == [("x.py", "edit"), ("y.py", "create")]


def test_tool_states_pending_and_odd_shapes(tmp_path):
    pending = {
        "type": "tool",
        "tool": "bash",
        "callID": "c1",
        "state": {"status": "pending", "input": {}},
    }
    odd = {
        "type": "tool",
        "tool": "task",
        "state": {"status": "completed", "input": "str", "output": {"a": 1}},
    }
    _synthetic_db(tmp_path / "oc", [(_asst(), [pending, odd, {"type": "tool"}])])
    s = OpenCodeAdapter(root=tmp_path / "oc").load("ses_syn")
    a, b, c = s.messages[0].tool_calls
    assert a.result is None and not a.is_error and a.exit_code is None
    assert b.arguments == {"value": "str"} and b.result == '{"a": 1}'
    assert c.name == "unknown" and c.arguments == {}


def test_test_run_failed_output_forces_exit_code(tmp_path):
    out = "collected 3 items\n=== 1 failed, 2 passed in 0.10s ==="
    _synthetic_db(
        tmp_path / "oc",
        [
            (_asst(), [_tool("bash", {"command": "python -m pytest -q tests/"}, out)])
        ],  # no exit meta
    )
    (tr,) = OpenCodeAdapter(root=tmp_path / "oc").load("ses_syn").test_runs
    assert (tr.passed, tr.failed, tr.exit_code) == (2, 1, 1)


def test_tool_result_truncated(tmp_path):
    _synthetic_db(
        tmp_path / "oc", [(_asst(), [_tool("bash", {"command": "cat big"}, "y" * 90_000)])]
    )
    s = OpenCodeAdapter(root=tmp_path / "oc").load("ses_syn")
    assert len(s.messages[0].tool_calls[0].result or "") <= 20_000


def test_limit_detection_variants(tmp_path):
    def err(name, **data):
        return {"error": {"name": name, "data": data}}

    _synthetic_db(
        tmp_path / "oc",
        [
            (
                _asst(
                    time={"created": T0, "completed": T0 + 1000},
                    **err(
                        "APIError",
                        message="Slow down",
                        statusCode=429,
                        responseHeaders={"Retry-After": "120"},
                    ),
                ),
                [],
            ),
            (
                _asst(**err("APIError", message="You exceeded your current quota", statusCode=400)),
                [],
            ),
            (_asst(**err("APIError", message="Bad request", statusCode=400)), []),
            (_asst(**err("MessageAbortedError", message="The operation was aborted.")), []),
            (_asst(**err("UnknownError")), []),
        ],
    )
    s = OpenCodeAdapter(root=tmp_path / "oc").load("ses_syn")
    assert [m.kind for m in s.messages] == ["limit", "limit", "error", "error", "error"]
    assert len(s.limit_events) == 2
    assert s.limit_events[0].resets_at == "2026-11-30T00:55:21.000Z"  # completed + 120 s
    assert s.messages[3].text.startswith("MessageAbortedError")
    assert s.messages[4].text == "UnknownError"


# --------------------------------------------------------------------------- robustness


def test_subagent_sessions_hidden_from_list_but_loadable(tmp_path):
    _synthetic_db(
        tmp_path / "oc",
        [({"role": "user"}, [{"type": "text", "text": "x"}])],
        parent_id="ses_parent",
    )
    ad = OpenCodeAdapter(root=tmp_path / "oc")
    assert ad.list_sessions() == []
    assert ad.load("ses_syn").messages[0].text == "x"


def test_unparsable_rows_are_skipped_with_warnings(tmp_path):
    db = _synthetic_db(
        tmp_path / "oc",
        [({"role": "user"}, [{"type": "text", "text": "good"}]), ({"role": "user"}, [])],
    )
    con = sqlite3.connect(db)
    con.execute("UPDATE message SET data = '{not json' WHERE id = 'msg_001'")
    con.execute("INSERT INTO part VALUES ('prt_bad','msg_000','ses_syn',9,9,'[1,2')")
    con.commit()
    con.close()
    s = OpenCodeAdapter(root=tmp_path / "oc").load("ses_syn")
    assert [m.text for m in s.messages] == ["good"]
    assert len(s.warnings) == 2


def test_legacy_tree_with_corrupt_and_truncated_files(legacy_root, tmp_path):
    root = tmp_path / "oc"
    shutil.copytree(legacy_root, root)
    mdir = root / "storage" / "message" / SID
    (mdir / "msg_99990000000aaaa.json").write_text('{"id": "msg_9999", "role": "assis')  # truncated
    (root / "storage" / "part" / "msg_00010000000aaaa" / "prt_zzz.json").write_text("garbage")
    s = OpenCodeAdapter(root=root).load(SID)
    assert len(s.test_runs) == 2 and len(s.warnings) == 2
    (root / "storage" / "session" / "x").mkdir()
    (root / "storage" / "session" / "x" / "ses_broken.json").write_text("{nope")
    assert [r.session_id for r in OpenCodeAdapter(root=root).list_sessions()] == [SID]


def test_oldest_layout_with_inline_parts(tmp_path):
    st = tmp_path / "oc" / "storage" / "session"
    (st / "info").mkdir(parents=True)
    (st / "message" / "ses_old").mkdir(parents=True)
    (st / "info" / "ses_old.json").write_text(
        json.dumps(
            {
                "id": "ses_old",
                "directory": "/o",
                "title": "old",
                "time": {"created": T0, "updated": T0},
            }
        )
    )
    (st / "message" / "ses_old" / "msg_1.json").write_text(
        json.dumps(
            {
                "id": "msg_1",
                "role": "user",
                "time": {"created": T0},
                "parts": [{"type": "text", "text": "inline hello"}],
            }
        )
    )
    ad = OpenCodeAdapter(root=tmp_path / "oc")
    assert ad.detect() is True
    assert ad.load("ses_old").messages[0].text == "inline hello"


def test_adapter_does_not_modify_legacy_fixture_tree(legacy_root):
    files = [p for p in legacy_root.rglob("*") if p.is_file()]
    before = {p: p.stat().st_mtime_ns for p in files}
    ad = OpenCodeAdapter(root=legacy_root)
    ad.detect(), ad.list_sessions(), ad.load(SID)
    assert before == {p: p.stat().st_mtime_ns for p in legacy_root.rglob("*") if p.is_file()}
