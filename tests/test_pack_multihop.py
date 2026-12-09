"""Claude -> Codex -> OpenCode: the second pack must keep the original goal (module E)."""

import json
import sys
from pathlib import Path

import jsonschema
import pytest
from test_pack_support import GH, call, msg

import hop.pack.multihop as mh
from hop.launch import BOOTSTRAP, bootstrap_prompt
from hop.model import Decision, FailedAttempt, HandoffPack, Session, TestRun
from hop.pack import build_pack, render_markdown, write_pack
from hop.pack.multihop import find_bootstrap, parse_bootstrap, real_user_messages

GOAL = "Fix parse_due_date so timezone offsets are kept"
SCHEMA = json.loads((Path(__file__).parent.parent / "schemas/handoff-pack.schema.json").read_text())


def _parent_pack(repo: Path, **kw) -> Path:
    p = HandoffPack(cwd=str(repo))
    p.facts.goal = kw.get("goal", GOAL)
    p.facts.decisions = [
        Decision("Use datetime.fromisoformat", "py3.11"),
        Decision("Never touch tests/", "user instruction"),
    ]
    p.facts.failed_attempts = [FailedAttempt("strptime with %z", "cannot parse +08:00")]
    p.facts.next_steps = ["Normalise the result to UTC", "Add a regression test"]
    p.last_test_run = TestRun(
        command="pytest -q", exit_code=1, passed=14, failed=1, summary="1 failed, 14 passed"
    )
    md, _js = write_pack(p, repo / ".hop")
    return md


def _hop2(repo, md, *extra):
    s = Session(agent="opencode", session_id="s2")
    s.messages = [msg("user", bootstrap_prompt(md)), *extra]
    return s


# ------------------------------------------------------------------------------ reproduction


def test_repro_second_hop_keeps_original_goal_and_last_test_run(repo):
    """Audit finding: Hop's own bootstrap prompt became the goal; goal and test result were lost."""
    parent_md = _parent_pack(repo)
    s = Session(agent="opencode", session_id="s2")
    s.messages = [
        msg("user", bootstrap_prompt(parent_md)),
        msg("assistant", "I read the pack and will continue."),
    ]
    pack = build_pack(repo, s)
    assert pack.facts.goal == GOAL
    assert pack.last_test_run is not None and pack.last_test_run.failed == 1
    assert pack.parent_pack


# ----------------------------------------------------------------------- recognising the prompt


def test_prompt_is_recognised_from_the_launch_template_and_the_path_is_parsed(tmp_path):
    md = tmp_path / ".hop" / "pack-1.md"
    info = parse_bootstrap(bootstrap_prompt(md))
    assert info is not None and info.pack == str(md)


def test_path_with_spaces_and_surrounding_whitespace(tmp_path):
    md = tmp_path / "my project" / ".hop" / "pack-1.md"
    info = parse_bootstrap("\n  " + bootstrap_prompt(md) + "  \n")
    assert info is not None and info.pack == str(md)


def test_recognition_follows_the_template_not_a_copied_string(monkeypatch):
    new = "Please load the Hop handoff pack from {pack} and then carry on."
    monkeypatch.setattr(mh, "BOOTSTRAP", new)
    monkeypatch.setattr(mh, "_FULL", mh._build_patterns()[0])
    monkeypatch.setattr(mh, "_HEAD", mh._build_patterns()[1])
    info = parse_bootstrap(new.format(pack="/x/.hop/pack-9.md"))
    assert info is not None and info.pack == "/x/.hop/pack-9.md"
    assert parse_bootstrap(BOOTSTRAP.format(pack="/x/p.md")) is None  # the old wording is gone


def test_a_cut_off_prompt_is_still_recognised():
    prefix = BOOTSTRAP.split("{pack}")[0]
    info = parse_bootstrap(prefix + "/x/.hop/pack-1.md - it hol")
    assert info is not None and info.pack == "/x/.hop/pack-1.md"


@pytest.mark.parametrize(
    "text",
    [
        "Please read the handoff pack and continue",
        "First read the Hop handoff pack at",  # no path at all and not our full prefix
        "You are taking over a coding session. Fix the parser.",
        "",
    ],
)
def test_ordinary_user_text_is_not_a_bootstrap_prompt(text):
    assert parse_bootstrap(text) is None


def test_only_user_messages_count_as_bootstrap():
    m = msg("assistant", bootstrap_prompt(Path("/x/p.md")))
    assert find_bootstrap([m]) is None and real_user_messages([m]) == []


# ----------------------------------------------------------- never goal / instruction / turn


def test_bootstrap_is_not_goal_decision_user_turn_tail_or_instruction(repo):
    md = _parent_pack(repo)
    pause_dir = repo / "pause"  # a path word that would classify as an instruction if not excluded
    pause_dir.mkdir()
    md2 = pause_dir / "pack-9.md"
    md2.write_text("x")
    s = Session(agent="opencode", session_id="s2")
    s.messages = [msg("user", bootstrap_prompt(md2)), msg("assistant", "ok, reading it")]
    pack = build_pack(repo, s)
    blob = json.dumps(pack.to_dict())
    assert "First read the Hop handoff pack" not in blob
    assert pack.user_messages == [] and pack.latest_instruction is None
    assert pack.recent_messages[0].role == "assistant"
    assert not any("ask the user to repeat" in d.text for d in pack.facts.decisions)
    assert "## User messages" not in render_markdown(pack)
    del md


def test_turn_numbers_start_at_the_first_human_message_after_the_bootstrap(repo):
    md = _parent_pack(repo)
    pack = build_pack(
        repo, _hop2(repo, md, msg("assistant", "ok"), msg("user", "also add logging"))
    )
    assert [(u.turn, u.text) for u in pack.user_messages] == [(1, "also add logging")]
    assert pack.facts.goal == GOAL  # a follow-up is not the original goal


def test_a_pause_typed_right_after_the_handoff_is_a_latest_instruction(repo):
    md = _parent_pack(repo)
    pack = build_pack(repo, _hop2(repo, md, msg("user", "先暂停，不要修改文件")))
    assert pack.latest_instruction is not None and pack.latest_instruction.turn == 1
    assert any(x.startswith("[superseded") for x in pack.facts.next_steps)


# ------------------------------------------------------------------------------ inheriting


def test_parent_is_recorded_and_a_json_sibling_is_read_for_an_md_prompt(repo):
    md = _parent_pack(repo)
    pack = build_pack(repo, _hop2(repo, md))
    assert pack.parent_pack == str(md.with_suffix(".json").resolve())
    jsonschema.validate(pack.to_dict(), SCHEMA)


def test_decisions_failed_attempts_and_next_steps_are_inherited(repo):
    md = _parent_pack(repo)
    pack = build_pack(repo, _hop2(repo, md))
    assert {d.text for d in pack.facts.decisions} >= {
        "Use datetime.fromisoformat",
        "Never touch tests/",
    }
    assert [a.text for a in pack.facts.failed_attempts] == ["strptime with %z"]
    assert pack.facts.next_steps[:2] == ["Normalise the result to UTC", "Add a regression test"]


def test_own_next_steps_are_not_replaced_and_decisions_are_merged_without_duplicates(repo):
    md = _parent_pack(repo)
    s = _hop2(
        repo,
        md,
        msg(
            "assistant",
            "Decision: use datetime.fromisoformat.\nNext steps:\n- Update the changelog",
        ),
    )
    pack = build_pack(repo, s)
    assert "Update the changelog" in pack.facts.next_steps
    assert "Normalise the result to UTC" not in pack.facts.next_steps
    keys = [d.text.lower().strip(". ") for d in pack.facts.decisions]
    assert len(keys) == len(set(keys))


def test_last_test_run_is_inherited_only_without_a_new_one(repo):
    md = _parent_pack(repo)
    own = _hop2(repo, md, msg("assistant", "running"))
    own.messages[-1].tool_calls = [
        call("Bash", "=== 3 passed in 0.1s ===", command="pytest -q", exit_code=0)
    ]
    pack = build_pack(repo, own)
    assert pack.last_test_run is not None and pack.last_test_run.passed == 3
    assert not any("inherited" in w for w in pack.warnings)
    inherited = build_pack(repo, _hop2(repo, md))
    assert inherited.last_test_run.failed == 1
    assert any("inherited from the parent pack" in w for w in inherited.warnings)


def test_a_fresh_rerun_wins_over_the_inherited_result(repo):
    md = _parent_pack(repo)
    pack = build_pack(
        repo,
        _hop2(repo, md),
        rerun_tests=[sys.executable, "-c", "print('=== 2 passed in 0.1s ===')"],
    )
    assert pack.last_test_run.source == "repo" and pack.last_test_run.passed == 2


def test_inheritance_is_not_attempted_without_a_bootstrap_prompt(repo):
    _parent_pack(repo)
    s = Session(agent="claude", session_id="s")
    s.messages = [msg("user", "Fix the parser please")]
    pack = build_pack(repo, s)
    assert pack.parent_pack is None and pack.facts.goal == "Fix the parser please"
    assert pack.last_test_run is None


def test_three_hops_keep_the_goal_and_chain_the_parents(repo):
    md1 = _parent_pack(repo)
    p2 = build_pack(repo, _hop2(repo, md1, msg("user", "also keep naive timestamps working")))
    md2, js2 = write_pack(p2, repo / ".hop")
    p3 = build_pack(repo, _hop2(repo, md2))
    assert p3.facts.goal == GOAL
    assert p3.parent_pack == str(js2.resolve())
    assert p3.last_test_run is not None and p3.last_test_run.failed == 1


# ------------------------------------------------------------------------- finding the parent


def test_missing_named_pack_falls_back_to_the_newest_pack_in_dot_hop(repo):
    older = _parent_pack(repo, goal="older goal")
    newer = _parent_pack(repo, goal=GOAL)
    import os

    os.utime(older.with_suffix(".json"), (1, 1))
    gone = repo / ".hop" / "pack-gone.md"
    pack = build_pack(repo, _hop2(repo, gone))
    assert pack.facts.goal == GOAL and pack.parent_pack == str(newer.with_suffix(".json").resolve())
    (w,) = [w for w in pack.warnings if "pack-gone.md" in w]
    assert "not found" in w and "newest pack" in w


def test_relative_path_in_the_prompt_is_resolved_against_the_repo(repo):
    md = _parent_pack(repo)
    rel = md.relative_to(repo)
    pack = build_pack(repo, _hop2(repo, rel))
    assert pack.facts.goal == GOAL


def test_no_parent_anywhere_gives_one_warning_and_no_crash(repo):
    pack = build_pack(repo, _hop2(repo, repo / ".hop" / "pack-nope.md"))
    assert pack.parent_pack is None and pack.facts.goal == ""
    assert (
        len([w for w in pack.warnings if "no parent pack could be found" in w or "not found" in w])
        == 2
    )
    assert render_markdown(pack)  # still renders


@pytest.mark.parametrize(
    "content",
    [
        "{ this is not json",
        "[]",
        '{"hello": "world"}',
        '{"schema_version": "0.1", "facts": "not-an-object"}',
        '{"schema_version": "0.1", "last_test_run": 5}',
        "\x00\x01\x02",
    ],
)
def test_damaged_parent_pack_only_adds_a_warning(repo, content):
    md = repo / ".hop" / "pack-bad.md"
    md.parent.mkdir(exist_ok=True)
    md.write_text("x")
    md.with_suffix(".json").write_text(content)
    pack = build_pack(repo, _hop2(repo, md, msg("assistant", "hi")))
    assert pack.parent_pack is None
    (w,) = [w for w in pack.warnings if "parent pack pack-bad.json" in w]
    assert "earlier hops are unavailable" in w


def test_oversized_parent_pack_is_refused(repo, monkeypatch):
    md = _parent_pack(repo)
    monkeypatch.setattr(mh, "MAX_PARENT_BYTES", 10)
    pack = build_pack(repo, _hop2(repo, md))
    assert pack.parent_pack is None and any("too large" in w for w in pack.warnings)


def test_a_directory_named_like_a_pack_does_not_crash(repo):
    d = repo / ".hop" / "pack-dir.json"
    d.mkdir(parents=True)
    pack = build_pack(repo, _hop2(repo, d.with_suffix(".md")))
    assert pack.parent_pack is None


# ----------------------------------------------------------------------------- redaction


def test_inherited_text_is_redacted(repo):
    p = HandoffPack(cwd=str(repo))
    p.facts.goal = f"Rotate the key {GH} then deploy"
    p.facts.decisions = [Decision(f"Use token {GH}", None)]
    p.last_test_run = TestRun(command="pytest", exit_code=1, output_tail=f"AWS_SECRET={GH}")
    md, js = write_pack(p, repo / ".hop")  # an old / unredacted pack on disk
    assert GH in js.read_text()
    pack = build_pack(repo, _hop2(repo, md))
    blob = json.dumps(pack.to_dict()) + render_markdown(pack)
    assert GH not in blob
    assert pack.redactions.count >= 3


def test_inherited_text_is_kept_verbatim_when_redaction_is_off(repo):
    p = HandoffPack(cwd=str(repo))
    p.facts.goal = f"key {GH}"
    md, _ = write_pack(p, repo / ".hop")
    assert GH in build_pack(repo, _hop2(repo, md), redact=False).facts.goal
