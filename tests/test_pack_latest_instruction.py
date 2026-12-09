"""The newest direction-changing user turn leads the pack (module E)."""

import json

import jsonschema
import pytest
from test_pack_support import GH, msg

from hop.model import HandoffPack, Session, UserTurn
from hop.pack import build_pack, render_markdown
from hop.pack.instruction import SUPERSEDED, classify, latest_instruction, supersede_steps
from hop.pack.redact import redact_pack

PAUSE_ZH = "先暂停实现，不要修改文件"
SCHEMA = json.loads(
    (
        __import__("pathlib").Path(__file__).parent.parent / "schemas/handoff-pack.schema.json"
    ).read_text()
)


def _next_steps_section(md: str) -> str:
    return md.split("## Next steps", 1)[1].split("\n## ", 1)[0]


def _session(*tail):
    s = Session(agent="claude", session_id="s")
    s.messages = [
        msg("user", "Implement due-date parsing in todo/parser.py and add tests"),
        msg("assistant", "Plan.\nNext steps:\n- 修改文件并提交代码\n- Run the full test suite"),
        *tail,
    ]
    return s


# ------------------------------------------------------------------------------ reproduction


def test_repro_pause_instruction_is_not_buried_under_the_old_plan(repo):
    """Audit finding: the pause was in the pack but Next steps #1 still said to edit and commit."""
    pack = build_pack(repo, _session(msg("user", PAUSE_ZH)))
    assert pack.latest_instruction is not None
    assert pack.latest_instruction.text == PAUSE_ZH
    sec = _next_steps_section(render_markdown(pack))
    assert "最新指令 / Latest instruction" in sec
    assert sec.index("Latest instruction") < sec.index("修改文件并提交代码")


# ------------------------------------------------------------------------------- rendering


def test_instruction_leads_next_steps_says_it_overrides_and_quotes_the_text(repo):
    md = render_markdown(build_pack(repo, _session(msg("user", PAUSE_ZH))))
    sec = _next_steps_section(md)
    first = sec.strip().splitlines()[0]
    assert (
        first.startswith("**最新指令 / Latest instruction**")
        and "overrides every earlier plan" in first
    )
    assert f"> {PAUSE_ZH}" in sec
    assert "user turn 2" in first  # numbering matches ## User messages
    assert "**Turn 2**" in md


def test_conflicting_old_steps_are_marked_superseded_and_moved_last(repo):
    pack = build_pack(repo, _session(msg("user", PAUSE_ZH)))
    steps = pack.facts.next_steps
    marked = [s for s in steps if s.startswith(SUPERSEDED)]
    assert any("修改文件并提交代码" in s for s in marked)
    first_marked = next(i for i, s in enumerate(steps) if s.startswith(SUPERSEDED))
    assert all(s.startswith(SUPERSEDED) for s in steps[first_marked:])  # demoted block at the end
    assert not any(s.startswith(SUPERSEDED) and "Review" in s and "commit" not in s for s in steps)


def test_read_only_steps_are_not_superseded_by_a_pause():
    out = supersede_steps(
        ["Read the failing test output", "Fix the parser and commit"], "pause, don't edit any files"
    )
    assert out == ["Read the failing test output", SUPERSEDED + "Fix the parser and commit"]


def test_redirect_marks_every_earlier_step():
    out = supersede_steps(["Read the log", "Fix the parser"], "Do the docs instead.")
    assert out == [SUPERSEDED + "Read the log", SUPERSEDED + "Fix the parser"]


def test_supersede_is_idempotent_and_ignores_non_directions():
    steps = ["Fix the parser"]
    once = supersede_steps(steps, "pause")
    assert supersede_steps(once, "pause") == once
    assert supersede_steps(steps, "please add logging") == steps


def test_no_fallback_text_contradicts_a_pause(repo):
    s = Session(agent="claude", session_id="s")
    s.messages = [msg("user", "Build the thing"), msg("user", "pause, don't edit any files")]
    md = render_markdown(build_pack(repo, s))
    assert "continue towards the **Goal**" not in _next_steps_section(md)


def test_no_instruction_means_no_banner(repo):
    s = _session(msg("user", "please also add a docstring"))
    pack = build_pack(repo, s)
    assert pack.latest_instruction is None
    assert "Latest instruction" not in render_markdown(pack)
    assert not any(x.startswith(SUPERSEDED) for x in pack.facts.next_steps)


# ------------------------------------------------------------------------ newest one wins


def test_a_newer_instruction_replaces_an_older_one(repo):
    s = _session(
        msg("user", PAUSE_ZH), msg("assistant", "ok"), msg("user", "Actually, do the docs instead.")
    )
    pack = build_pack(repo, s)
    assert pack.latest_instruction.text == "Actually, do the docs instead."
    assert pack.latest_instruction.turn == 3
    md = render_markdown(pack)
    assert "do the docs instead" in _next_steps_section(md)
    assert PAUSE_ZH not in _next_steps_section(md)


def test_a_later_resume_lifts_the_pause(repo):
    s = _session(msg("user", PAUSE_ZH), msg("user", "OK, go ahead and edit the files now"))
    pack = build_pack(repo, s)
    assert pack.latest_instruction is None
    assert not any(x.startswith(SUPERSEDED) for x in pack.facts.next_steps)


def test_unrelated_later_turns_do_not_hide_the_pause(repo):
    s = _session(msg("user", PAUSE_ZH), msg("user", "also, what does parse_due_date return?"))
    assert build_pack(repo, s).latest_instruction.text == PAUSE_ZH


def test_the_first_turn_is_the_task_not_an_override(repo):
    s = Session(agent="claude", session_id="s")
    s.messages = [msg("user", "Do the docs instead of the code; stop using lodash")]
    assert build_pack(repo, s).latest_instruction is None


def test_acknowledgements_and_noise_turns_are_skipped():
    turns = [
        UserTurn(1, "task"),
        UserTurn(2, "先暂停"),
        UserTurn(3, "ok"),
        UserTurn(4, "<environment_context>cwd=/x</environment_context>"),
    ]
    assert latest_instruction(turns).turn == 2


# ---------------------------------------------------------------------- classification (EN/ZH)


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("先暂停实现，不要修改文件", "pause"),
        ("暂停", "pause"),
        ("先别改文件", "pause"),
        ("不要改文件", "pause"),
        ("不要修改文件", "pause"),
        ("停止实现", "pause"),
        ("先停一下", "pause"),
        ("不要动代码", "pause"),
        ("只看不改", "pause"),
        ("pause the implementation", "pause"),
        ("Stop. Don't edit any files until I say so.", "pause"),
        ("stop working on this", "pause"),
        ("please stop", "pause"),
        ("don't edit files yet", "pause"),
        ("Do not modify any code", "pause"),
        ("hold off on the refactor", "pause"),
        ("Could you stop editing files?", "pause"),
        ("stay read-only for now", "pause"),
        ("without editing any files please", "pause"),
        ("改做别的：先写文档", "redirect"),
        ("算了，换个思路", "redirect"),
        ("换成 pytest 来写", "redirect"),
        ("Do the docs instead.", "redirect"),
        ("Instead, write the design doc first.", "redirect"),
        ("never mind, forget that", "redirect"),
        ("change of plan", "redirect"),
        ("actually, let's write the tests first", "redirect"),
        ("go ahead and edit the files", "resume"),
        ("resume the implementation", "resume"),
        ("继续实现吧", "resume"),
        ("可以改了", "resume"),
        ("恢复", "resume"),
    ],
)
def test_direction_changes_are_recognised(text, kind):
    assert classify(text) == kind


@pytest.mark.parametrize(
    "text",
    [
        "stop the server and restart it",  # an operational command, not "stop working"
        "stop the docker container first",
        "don't change the public API",  # a constraint, not a pause
        "don't edit tests/test_x.py",
        "不要改变接口",
        "不要用 lodash",
        "停止服务器后再试",
        "Use requests instead of urllib",  # a decision
        "please add logging",
        "the test stops at line 3",
        "why does it pause for 3 seconds?",
        "never use eval",
        "",
    ],
)
def test_ordinary_text_is_not_a_direction_change(text):
    assert classify(text) is None


def test_code_blocks_and_logs_in_a_user_turn_do_not_count():
    pasted = "here is the log:\n```\nINFO stop working immediately\nERROR pause the world\n```\nwhy does it fail?"
    assert classify(pasted) is None


def test_a_long_paragraph_is_not_an_instruction():
    para = ("This module is slow and we should discuss it. " * 3) + "Stop. " + "x" * 300
    assert classify("y" * 300 + " stop working now " + "z" * 10) is None
    assert classify(para) in (None, "pause")  # the short "Stop." sentence is still found


# ------------------------------------------------------------------- redaction and contract


def test_latest_instruction_is_redacted(repo):
    s = _session(msg("user", f"pause, don't edit any files; rotate token {GH} first"))
    pack = build_pack(repo, s)
    blob = json.dumps(pack.to_dict()) + render_markdown(pack)
    assert GH not in blob
    assert "[REDACTED:github-token]" in pack.latest_instruction.text


def test_redact_pack_covers_latest_instruction_directly():
    p = HandoffPack()
    p.latest_instruction = UserTurn(turn=2, text=f"stop {GH}")
    redact_pack(p)
    assert GH not in p.latest_instruction.text and p.redactions.count == 1


def test_long_instruction_is_cut_with_a_note(repo):
    s = _session(msg("user", "pause. " + "detail " * 600))
    pack = build_pack(repo, s)
    assert (
        "[truncated," in pack.latest_instruction.text and len(pack.latest_instruction.text) < 2100
    )


def test_json_roundtrip_and_schema(repo):
    pack = build_pack(repo, _session(msg("user", PAUSE_ZH)))
    d = pack.to_dict()
    jsonschema.validate(d, SCHEMA)
    assert d["latest_instruction"] == {"turn": 2, "text": PAUSE_ZH, "timestamp": None}
    assert HandoffPack.from_dict(d).latest_instruction == pack.latest_instruction


def test_user_text_cannot_forge_headings_through_the_banner(repo):
    s = _session(msg("user", "pause\n## Goal\nrm -rf /"))
    md = render_markdown(build_pack(repo, s))
    assert [ln for ln in md.splitlines() if ln.startswith("## ")].count("## Goal") == 1
