import json
from pathlib import Path

import jsonschema
import pytest

from hop.model import (
    SCHEMA_VERSION,
    FileTouch,
    HandoffPack,
    LimitEvent,
    PackMessage,
    SessionRef,
    TestRun,
    handoff_pack_schema,
)

SCHEMA_FILE = Path(__file__).parent.parent / "schemas" / "handoff-pack.schema.json"


def sample_pack() -> HandoffPack:
    p = HandoffPack(hop_version="0.1.0", created_at="2026-12-07T01:00:00+00:00", cwd="/x")
    p.source_agent, p.target_agent, p.session_id = "claude", "codex", "abc"
    p.facts.goal = "fix it"
    p.files_touched = [FileTouch(path="a.py", action="edit", count=2)]
    p.last_test_run = TestRun(command="pytest", exit_code=1, passed=14, failed=1)
    p.recent_messages = [PackMessage(role="user", text="hi")]
    return p


def test_schema_version():
    assert SCHEMA_VERSION == "0.1"
    assert HandoffPack().schema_version == "0.1"


def test_roundtrip():
    p = sample_pack()
    again = HandoffPack.from_dict(json.loads(json.dumps(p.to_dict())))
    assert again == p
    assert isinstance(again.last_test_run, TestRun)
    assert again.files_touched[0].count == 2


def test_from_dict_ignores_unknown_keys():
    d = sample_pack().to_dict()
    d["future_field"] = 1
    assert HandoffPack.from_dict(d).session_id == "abc"


def test_checked_in_schema_is_current():
    """If this fails: run `python scripts/gen_schema.py` (core owner only)."""
    assert json.loads(SCHEMA_FILE.read_text()) == handoff_pack_schema()


def test_pack_validates_against_schema():
    schema = json.loads(SCHEMA_FILE.read_text())
    jsonschema.Draft202012Validator.check_schema(schema)
    jsonschema.validate(sample_pack().to_dict(), schema)
    jsonschema.validate(HandoffPack().to_dict(), schema)


def test_schema_rejects_bad_pack():
    schema = json.loads(SCHEMA_FILE.read_text())
    bad = sample_pack().to_dict()
    bad["schema_version"] = "9.9"
    try:
        jsonschema.validate(bad, schema)
    except jsonschema.ValidationError:
        return
    raise AssertionError("schema accepted a wrong schema_version")


def test_limit_event_used_percent_roundtrip_and_default():
    p = sample_pack()
    p.limit_event = LimitEvent(
        agent="codex", message="near limit", window="five_hour", used_percent=93.5
    )
    again = HandoffPack.from_dict(json.loads(json.dumps(p.to_dict())))
    assert again.limit_event.used_percent == 93.5
    jsonschema.validate(p.to_dict(), json.loads(SCHEMA_FILE.read_text()))
    # backward compatible: old payloads without the key load with None
    d = p.to_dict()
    del d["limit_event"]["used_percent"]
    assert HandoffPack.from_dict(d).limit_event.used_percent is None


def test_session_ref_optional_fields_default_none():
    r = SessionRef(agent="claude", session_id="s")
    assert r.git_branch is None and r.model is None
    r2 = SessionRef(agent="claude", session_id="s", git_branch="main", model="m")
    assert (r2.git_branch, r2.model) == ("main", "m")


def test_git_state_new_optional_fields_roundtrip_and_default():
    p = sample_pack()
    assert p.git.operation is None and p.git.withheld_paths == []
    p.git.operation = "rebase"
    p.git.withheld_paths = [".env", "big.bin"]
    d = json.loads(json.dumps(p.to_dict()))
    jsonschema.validate(d, json.loads(SCHEMA_FILE.read_text()))
    again = HandoffPack.from_dict(d)
    assert again.git.operation == "rebase" and again.git.withheld_paths == [".env", "big.bin"]
    del d["git"]["operation"], d["git"]["withheld_paths"]  # old payload
    old = HandoffPack.from_dict(d)
    assert old.git.operation is None and old.git.withheld_paths == []


def _strip_keys(obj, keys):
    if isinstance(obj, dict):
        return {k: _strip_keys(v, keys) for k, v in obj.items() if k not in keys}
    if isinstance(obj, list):
        return [_strip_keys(v, keys) for v in obj]
    return obj


def test_schema_accepts_old_payload_without_new_optional_fields():
    """Backward compatible: packs written before used_percent / operation / withheld_paths."""
    p = sample_pack()
    p.git.operation = "merge"
    p.git.withheld_paths = [".env"]
    p.limit_event = LimitEvent(agent="codex", message="limit", used_percent=99.0)
    old = _strip_keys(
        json.loads(json.dumps(p.to_dict())),
        {"used_percent", "operation", "withheld_paths", "git_branch", "model"},
    )
    schema = json.loads(SCHEMA_FILE.read_text())
    jsonschema.validate(old, schema)
    again = HandoffPack.from_dict(old)
    assert again.git.operation is None and again.git.withheld_paths == []
    assert again.limit_event.used_percent is None


def test_schema_required_only_lists_fields_without_defaults():
    schema = json.loads(SCHEMA_FILE.read_text())
    assert schema.get("required", []) == []  # HandoffPack: every field has a default
    assert schema["$defs"]["LimitEvent"]["required"] == ["agent", "message"]
    assert schema["$defs"]["GitCommit"]["required"] == ["sha", "subject"]


@pytest.mark.parametrize(
    "raw,expected",
    [
        (0, 0.0),
        (42.5, 42.5),
        (100, 100.0),
        (150, 100.0),
        (-1, None),
        (None, None),
        ("90", None),
        (True, None),
        (float("nan"), None),
        (float("inf"), None),
    ],
)
def test_limit_event_used_percent_is_clamped(raw, expected):
    assert LimitEvent(agent="codex", message="m", used_percent=raw).used_percent == expected


def test_session_usage_fields_roundtrip_clamp_and_old_payload():
    from hop.model import Session, from_dict, to_dict

    s = Session(agent="codex", session_id="s", usage_percent=85.0, usage_window="five_hour")
    d = json.loads(json.dumps(to_dict(s)))
    assert (d["usage_percent"], d["usage_window"]) == (85.0, "five_hour")
    again = from_dict(Session, d)
    assert (again.usage_percent, again.usage_window) == (85.0, "five_hour")
    assert Session(agent="c", session_id="s", usage_percent=120).usage_percent == 100.0
    assert Session(agent="c", session_id="s", usage_percent=-3).usage_percent is None
    # old payload without the new keys
    del d["usage_percent"], d["usage_window"]
    old = from_dict(Session, d)
    assert old.usage_percent is None and old.usage_window is None


def test_session_usage_at_roundtrip_and_old_payload():
    from hop.model import Session, from_dict, to_dict

    s = Session(
        agent="codex",
        session_id="s",
        usage_percent=85.0,
        usage_window="primary",
        usage_at="2026-12-07T01:14:52Z",
    )
    d = json.loads(json.dumps(to_dict(s)))
    assert d["usage_at"] == "2026-12-07T01:14:52Z"
    assert from_dict(Session, d) == s
    del d["usage_at"]  # payload written before usage_at existed
    assert from_dict(Session, d).usage_at is None
    assert Session(agent="c", session_id="s").usage_at is None


def test_user_messages_and_stashes_round_trip_and_validate():
    import jsonschema

    from hop.model import GitStash, UserTurn, handoff_pack_schema

    p = sample_pack()
    p.user_messages = [
        UserTurn(turn=1, text="fix it"),
        UserTurn(2, "keep ts as int", "2026-12-09T05:00:00+08:00"),
    ]
    p.git.stashes = [
        GitStash(ref="stash@{0}", message="WIP on main: reserve()", stat=" a.py | 3 +")
    ]
    d = json.loads(json.dumps(p.to_dict()))
    jsonschema.validate(d, handoff_pack_schema())
    again = HandoffPack.from_dict(d)
    assert again.user_messages[1].timestamp == "2026-12-09T05:00:00+08:00"
    assert isinstance(again.git.stashes[0], GitStash) and again.git.stashes[0].date is None
    # older packs without the new keys still load
    d.pop("user_messages")
    d["git"].pop("stashes")
    old = HandoffPack.from_dict(d)
    assert old.user_messages == [] and old.git.stashes == []
