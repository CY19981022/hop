"""Inherited next steps and the "[superseded ...]" label (module E)."""

import json

from test_pack_inherited_instruction import PAUSE, _continuation, _pack_a, _session_a
from test_pack_support import msg

from hop.model import HandoffPack, Session
from hop.pack import build_pack, write_pack
from hop.pack.builder import _add_ground_truth_steps
from hop.pack.instruction import SUPERSEDED


def _inherited(pack, repo):
    """The pack's next steps without the ones derived from the verified repo state (dirty repo)."""
    gt = HandoffPack(git=pack.git, last_test_run=pack.last_test_run)
    _add_ground_truth_steps(gt, repo)
    extra = {x.removeprefix(SUPERSEDED) for x in gt.facts.next_steps}
    return [s for s in pack.facts.next_steps if s.removeprefix(SUPERSEDED) not in extra]


def _no_prefix(steps):
    return [s for s in steps if s.startswith(SUPERSEDED)] == []


# ------------------------------------------------------------------------------ reproduction


def test_repro_resume_clears_the_superseded_label_inherited_with_next_steps(repo):
    """A ends with a pause (its edit step is labelled superseded); B says "继续实现吧"."""
    pack_a, md_a, _ = _pack_a(repo)
    assert any(s.startswith(SUPERSEDED) for s in pack_a.facts.next_steps)  # precondition

    pack_b = build_pack(repo, _continuation(repo, md_a, msg("user", "继续实现吧，可以改了")))
    assert pack_b.latest_instruction is None
    assert _no_prefix(pack_b.facts.next_steps)
    assert "修改文件并提交代码" in pack_b.facts.next_steps  # the step itself survives


# -------------------------------------------------------------- no instruction in this hop


def test_no_instruction_at_all_also_drops_a_stale_label(repo):
    """The parent JSON carries a label but no latest_instruction (e.g. an older / edited pack)."""
    p = HandoffPack(cwd=str(repo))
    p.facts.goal = "Ship it"
    p.facts.next_steps = ["Run the tests", SUPERSEDED + "Edit the parser"]
    md, _ = write_pack(p, repo / ".hop")
    pack_b = build_pack(repo, _continuation(repo, md))
    assert pack_b.latest_instruction is None
    assert _inherited(pack_b, repo) == ["Edit the parser", "Run the tests"]


def test_read_only_follow_up_keeps_edit_steps_superseded(repo):
    _, md_a, _ = _pack_a(repo)
    pack_b = build_pack(repo, _continuation(repo, md_a, msg("user", "what does it return?")))
    assert pack_b.latest_instruction is not None
    assert SUPERSEDED + "修改文件并提交代码" in pack_b.facts.next_steps


def test_demoted_steps_go_in_front_of_the_kept_ones_in_json_order(repo):
    p = HandoffPack(cwd=str(repo))
    p.facts.next_steps = [
        "kept one",
        "kept two",
        SUPERSEDED + "demoted one",
        SUPERSEDED + "demoted two",
    ]
    md, _ = write_pack(p, repo / ".hop")
    pack_b = build_pack(repo, _continuation(repo, md, msg("user", "go ahead and continue")))
    assert _inherited(pack_b, repo) == ["demoted one", "demoted two", "kept one", "kept two"]


def test_kept_steps_are_untouched_and_keep_their_relative_order(repo):
    p = HandoffPack(cwd=str(repo))
    p.facts.next_steps = ["alpha", SUPERSEDED + "beta", "gamma", SUPERSEDED + "delta"]
    md, _ = write_pack(p, repo / ".hop")
    pack_b = build_pack(repo, _continuation(repo, md, msg("user", "继续实现吧")))
    steps = _inherited(pack_b, repo)
    assert [s for s in steps if s in ("alpha", "gamma")] == ["alpha", "gamma"]
    assert steps.index("beta") < steps.index("delta")
    assert steps.index("beta") < steps.index("alpha")


def test_steps_without_any_label_are_unchanged(repo):
    p = HandoffPack(cwd=str(repo))
    p.facts.next_steps = ["one", "two", "three"]
    md, _ = write_pack(p, repo / ".hop")
    for extra in ((), (msg("user", "继续实现吧"),)):
        pack_b = build_pack(repo, _continuation(repo, md, *extra))
        assert _inherited(pack_b, repo) == ["one", "two", "three"]


def test_a_step_the_user_literally_wrote_is_not_mangled(repo):
    p = HandoffPack(cwd=str(repo))
    p.facts.next_steps = ["superseded by the latest instruction is a phrase", "plain"]
    md, _ = write_pack(p, repo / ".hop")
    pack_b = build_pack(repo, _continuation(repo, md))
    assert _inherited(pack_b, repo) == ["superseded by the latest instruction is a phrase", "plain"]


def test_own_next_steps_are_not_reordered_by_the_parent(repo):
    """The own session's steps win (parent next_steps are not inherited), so nothing to restore."""
    _, md_a, _ = _pack_a(repo)
    s = _continuation(
        repo, md_a, msg("assistant", "Next steps:\n- Update the changelog"), msg("user", "继续吧")
    )
    pack_b = build_pack(repo, s)
    assert "Update the changelog" in pack_b.facts.next_steps


# --------------------------------------------------------------- an instruction is still in force


def test_inherited_instruction_keeps_exactly_one_prefix(repo):
    _, md_a, _ = _pack_a(repo)
    pack_b = build_pack(repo, _continuation(repo, md_a))  # silent hop: inherits the pause
    md_b, _ = write_pack(pack_b, repo / ".hop")
    pack_c = build_pack(repo, _continuation(repo, md_b))
    for hop in (pack_b, pack_c):
        assert hop.latest_instruction is not None and hop.latest_instruction.text == PAUSE
        labelled = [s for s in hop.facts.next_steps if SUPERSEDED in s]
        assert labelled
        assert all(s.count(SUPERSEDED) == 1 and s.startswith(SUPERSEDED) for s in labelled)
    assert pack_b.facts.next_steps == pack_c.facts.next_steps  # no growth from B to C


def test_a_new_instruction_here_does_not_stack_prefixes(repo):
    _, md_a, _ = _pack_a(repo)
    pack_b = build_pack(repo, _continuation(repo, md_a, msg("user", "Do the docs instead.")))
    assert pack_b.latest_instruction is not None
    assert all(s.count(SUPERSEDED) <= 1 for s in pack_b.facts.next_steps)
    assert any(s.startswith(SUPERSEDED) for s in pack_b.facts.next_steps)


def test_a_parent_with_a_doubled_prefix_is_normalised_to_one(repo):
    p = HandoffPack(cwd=str(repo))
    p.facts.next_steps = [SUPERSEDED + SUPERSEDED + "Edit the parser", "Read the log"]
    md, js = write_pack(p, repo / ".hop")
    d = json.loads(js.read_text())
    d["latest_instruction"] = {"turn": 2, "text": "pause, don't edit any files"}
    js.write_text(json.dumps(d))
    pack_b = build_pack(repo, _continuation(repo, md))
    assert pack_b.latest_instruction is not None
    assert all(s.count(SUPERSEDED) <= 1 for s in pack_b.facts.next_steps)


def test_sessions_without_a_parent_are_unaffected(repo):
    pack = build_pack(repo, _session_a())
    assert any(s.startswith(SUPERSEDED) for s in pack.facts.next_steps)
    s = Session(agent="claude", session_id="n")
    s.messages = [msg("user", "Implement the parser"), msg("assistant", "Next steps:\n- Edit it")]
    assert build_pack(repo, s).facts.next_steps
