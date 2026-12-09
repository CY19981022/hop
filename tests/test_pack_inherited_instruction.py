"""A pause survives further hops in which nobody said anything new (module E)."""

import json
from pathlib import Path

import jsonschema
import pytest
from test_pack_support import GH, msg

from hop.launch import bootstrap_prompt
from hop.model import HandoffPack, Session, UserTurn
from hop.pack import build_pack, render_markdown, write_pack

PAUSE = "暂停，不要改文件"
SCHEMA = json.loads((Path(__file__).parent.parent / "schemas/handoff-pack.schema.json").read_text())


def _session_a() -> Session:
    s = Session(agent="claude", session_id="a")
    s.messages = [
        msg("user", "Implement due-date parsing in todo/parser.py"),
        msg("assistant", "Plan.\nNext steps:\n- 修改文件并提交代码\n- Run the full test suite"),
        msg("user", PAUSE),
    ]
    return s


def _continuation(repo: Path, parent_md: Path, *extra, agent="codex") -> Session:
    s = Session(agent=agent, session_id="x")
    s.messages = [msg("user", bootstrap_prompt(parent_md)), *extra]
    return s


def _pack_a(repo: Path):
    pack = build_pack(repo, _session_a())
    md, js = write_pack(pack, repo / ".hop")
    return pack, md, js


# ------------------------------------------------------------------------------ reproduction


def test_repro_pause_survives_two_hops_in_which_nobody_spoke(repo):
    """A ends with "暂停，不要改文件"; B and C only contain Hop's bootstrap prompt."""
    pack_a, md_a, _ = _pack_a(repo)
    assert pack_a.latest_instruction.text == PAUSE

    pack_b = build_pack(repo, _continuation(repo, md_a))
    md_b, _ = write_pack(pack_b, repo / ".hop")
    pack_c = build_pack(repo, _continuation(repo, md_b, agent="opencode"))

    for hop in (pack_b, pack_c):
        assert hop.latest_instruction is not None
        assert hop.latest_instruction.text == PAUSE
        assert any("latest instruction" in w and "inherited" in w for w in hop.warnings)
        md = render_markdown(hop)
        sec = md.split("## Next steps", 1)[1].split("\n## ", 1)[0]
        assert "最新指令 / Latest instruction" in sec
        assert f"> {PAUSE}" in sec
        assert any(
            s.startswith("[superseded by the latest instruction]") for s in hop.facts.next_steps
        )


# ------------------------------------------------------------- the current session decides


def test_a_new_instruction_in_this_session_wins(repo):
    _, md_a, _ = _pack_a(repo)
    pack_b = build_pack(repo, _continuation(repo, md_a, msg("user", "Do the docs instead.")))
    assert pack_b.latest_instruction.text == "Do the docs instead."
    assert not any("inherited" in w for w in pack_b.warnings)


def test_a_resume_in_this_session_clears_the_inherited_pause(repo):
    _, md_a, _ = _pack_a(repo)
    pack_b = build_pack(repo, _continuation(repo, md_a, msg("user", "继续实现吧，可以改了")))
    assert pack_b.latest_instruction is None
    assert "修改文件并提交代码" in pack_b.facts.next_steps


def test_read_only_follow_up_preserves_the_inherited_pause(repo):
    _, md_a, _ = _pack_a(repo)
    pack_b = build_pack(
        repo, _continuation(repo, md_a, msg("user", "what does parse_due_date return?"))
    )
    assert pack_b.latest_instruction.text == PAUSE


def test_only_assistant_turns_after_the_bootstrap_still_inherit(repo):
    _, md_a, _ = _pack_a(repo)
    pack_b = build_pack(repo, _continuation(repo, md_a, msg("assistant", "I read the pack.")))
    assert pack_b.latest_instruction is not None and pack_b.latest_instruction.text == PAUSE


def test_parent_without_an_instruction_inherits_nothing(repo):
    s = Session(agent="claude", session_id="a")
    s.messages = [
        msg("user", "Implement the parser"),
        msg("assistant", "ok"),
        msg("user", "thanks"),
    ]
    md_a, _ = write_pack(build_pack(repo, s), repo / ".hop")
    pack_b = build_pack(repo, _continuation(repo, md_a))
    assert pack_b.latest_instruction is None
    assert not any("latest instruction" in w for w in pack_b.warnings)


def test_sessions_that_are_not_continuations_never_inherit(repo):
    _pack_a(repo)  # a pack sits in .hop/, but this session was not started from a bootstrap
    s = Session(agent="claude", session_id="z")
    s.messages = [msg("assistant", "hello")]
    assert build_pack(repo, s).latest_instruction is None


# ------------------------------------------------------------------------ damaged parent field


def _rewrite_parent(js: Path, value, drop=False) -> None:
    d = json.loads(js.read_text())
    if drop:
        d.pop("latest_instruction", None)
    else:
        d["latest_instruction"] = value
    js.write_text(json.dumps(d))


def test_parent_without_the_field_is_fine(repo):
    _, md_a, js_a = _pack_a(repo)
    _rewrite_parent(js_a, None, drop=True)
    pack_b = build_pack(repo, _continuation(repo, md_a))
    assert pack_b.latest_instruction is None and pack_b.parent_pack


@pytest.mark.parametrize(
    "value",
    [
        "暂停，不要改文件",
        42,
        [],
        {"text": 5},
        {"turn": "x", "text": "pause"},
        {"turn": 2},
        {"turn": 2, "text": "   "},
        {"turn": True, "text": "pause"},
        {"turn": 2, "text": "pause", "timestamp": 7},
    ],
)
def test_damaged_latest_instruction_only_adds_a_warning(repo, value):
    _, md_a, js_a = _pack_a(repo)
    _rewrite_parent(js_a, value)
    pack_b = build_pack(repo, _continuation(repo, md_a))
    assert pack_b.latest_instruction is None
    assert pack_b.parent_pack  # the rest of the parent is still inherited
    assert pack_b.facts.goal == "Implement due-date parsing in todo/parser.py"
    assert len([w for w in pack_b.warnings if "latest_instruction" in w]) == 1


def test_damaged_field_does_not_matter_when_this_session_changes_direction(repo):
    _, md_a, js_a = _pack_a(repo)
    _rewrite_parent(js_a, "garbage")
    pack_b = build_pack(repo, _continuation(repo, md_a, msg("user", "Do the docs instead.")))
    assert pack_b.latest_instruction.text == "Do the docs instead."
    assert not any("latest_instruction" in w for w in pack_b.warnings)


# -------------------------------------------------------------------- redaction, schema, banner


def test_inherited_latest_instruction_is_redacted(repo):
    p = HandoffPack(cwd=str(repo))
    p.facts.goal = "Ship it"
    p.latest_instruction = UserTurn(2, f"pause; the token is {GH}")
    md, js = write_pack(p, repo / ".hop")  # an old / unredacted parent on disk
    assert GH in js.read_text()
    pack_b = build_pack(repo, _continuation(repo, md))
    blob = json.dumps(pack_b.to_dict()) + render_markdown(pack_b)
    assert GH not in blob and "[REDACTED:github-token]" in pack_b.latest_instruction.text
    d = pack_b.to_dict()
    jsonschema.validate(d, SCHEMA)


@pytest.mark.parametrize(
    ("follow_up", "paused"),
    [
        ("The staging service will resume at noon.", True),
        ("测试服务已经恢复。", True),
        ("Do not resume yet.", True),
        ("Could you continue explaining the log output?", True),
        ("Please continue the read-only review.", True),
        ("Please resume only after I approve the audit.", True),
        ("Please continue with the implementation after I approve.", True),
        ("继续实现前先等我确认。", True),
        ("Please continue with the implementation.", False),
        ("Please continue.", False),
        ("Continue.", False),
        ("继续吧", False),
        ("好的，继续实现吧", False),
    ],
)
def test_only_an_explicit_resume_lifts_an_inherited_pause(repo, follow_up, paused):
    _, md_a, _ = _pack_a(repo)
    result = build_pack(repo, _continuation(repo, md_a, msg("user", follow_up)))
    assert (result.latest_instruction is not None) == paused
    assert (
        any(
            step.startswith("[superseded by the latest instruction]")
            for step in result.facts.next_steps
        )
        == paused
    )
