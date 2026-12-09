"""A relayed session keeps the parent pack's goal (module E)."""

import pytest
from test_pack_inherited_instruction import _continuation
from test_pack_support import msg

from hop.launch import bootstrap_prompt
from hop.model import HandoffPack, Session
from hop.pack import build_pack, write_pack
from hop.pack.instruction import classify

X = "Fix parse_due_date so timezone offsets are kept"
Y = "Add a --json flag to the export command"


def _parent(repo, goal=X):
    p = HandoffPack(cwd=str(repo))
    p.facts.goal = goal
    md, js = write_pack(p, repo / ".hop")
    return md, js


def _no_original_goal_warning(pack):
    assert not any("original goal from parent pack" in w for w in pack.warnings)


# ------------------------------------------------------------------- relayed, parent found


def test_new_task_in_this_hop_goes_to_user_messages_and_goal_stays_the_parents(repo):
    md_a, _ = _parent(repo)
    pack_b = build_pack(repo, _continuation(repo, md_a, msg("user", Y)))
    assert pack_b.facts.goal == X
    assert [u.text for u in pack_b.user_messages] == [Y]
    assert pack_b.latest_instruction is None  # a plain new task is not a direction change
    _no_original_goal_warning(pack_b)


@pytest.mark.parametrize("text", ["改做 X", "instead do X", "Instead, do X.", "改做文档"])
def test_a_direction_change_after_the_handoff_leads_next_steps_without_changing_goal(repo, text):
    md_a, _ = _parent(repo)
    pack_b = build_pack(repo, _continuation(repo, md_a, msg("user", text)))
    assert pack_b.facts.goal == X
    assert pack_b.latest_instruction is not None and pack_b.latest_instruction.text == text
    assert [u.text for u in pack_b.user_messages] == [text]
    _no_original_goal_warning(pack_b)


def test_a_supplementary_remark_does_not_change_the_goal(repo):
    md_a, _ = _parent(repo)
    pack_b = build_pack(repo, _continuation(repo, md_a, msg("user", "also add logging")))
    assert pack_b.facts.goal == X


def test_a_title_generated_from_the_bootstrap_prompt_does_not_block_inheritance(repo):
    md_a, _ = _parent(repo)
    s = _continuation(repo, md_a)
    s.title = " ".join(bootstrap_prompt(md_a).split())[:80]
    pack_b = build_pack(repo, s)
    assert pack_b.facts.goal == X


def test_any_title_is_ignored_when_the_parent_was_read(repo):
    md_a, _ = _parent(repo)
    s = _continuation(repo, md_a, msg("user", Y))
    s.title = "Some unrelated session title"
    assert build_pack(repo, s).facts.goal == X


def test_parent_without_a_goal_falls_back_to_this_sessions_goal(repo):
    md_a, _ = _parent(repo, goal="")
    s = _continuation(repo, md_a, msg("user", Y))
    s.title = "title"
    pack_b = build_pack(repo, s)
    assert pack_b.parent_pack  # the parent was read, it just has no goal
    assert pack_b.facts.goal == Y


def _bootstrap_title(md):
    return " ".join(bootstrap_prompt(md).split())[:80]


def test_empty_parent_goal_and_a_real_user_message_y(repo):
    md_a, _ = _parent(repo, goal="")
    s = _continuation(repo, md_a, msg("user", Y))
    assert build_pack(repo, s).facts.goal == Y


def test_empty_parent_goal_and_a_bootstrap_derived_title(repo):
    md_a, _ = _parent(repo, goal="")
    s = _continuation(repo, md_a)
    s.title = _bootstrap_title(md_a)
    pack_b = build_pack(repo, s)
    assert pack_b.parent_pack
    assert pack_b.facts.goal == ""


def test_empty_parent_goal_and_an_unrelated_title(repo):
    md_a, _ = _parent(repo, goal="")
    s = _continuation(repo, md_a)
    s.title = "Refactor the parser"
    assert build_pack(repo, s).facts.goal == "Refactor the parser"


def test_non_empty_parent_goal_still_wins_over_this_sessions_goal(repo):
    md_a, _ = _parent(repo)
    s = _continuation(repo, md_a, msg("user", Y))
    s.title = "Refactor the parser"
    assert build_pack(repo, s).facts.goal == X


# --------------------------------------------- bootstrap seen, but parent missing / damaged


def _lost_parent(repo):
    return repo / ".hop" / "pack-gone.md"


def test_missing_parent_uses_this_sessions_goal_but_not_the_bootstrap_prompt(repo):
    s = _continuation(repo, _lost_parent(repo))
    s.title = " ".join(bootstrap_prompt(_lost_parent(repo)).split())[:80]
    pack = build_pack(repo, s)
    assert pack.parent_pack is None
    assert pack.facts.goal == ""


def test_damaged_parent_uses_this_sessions_goal_but_not_a_bootstrap_derived_title(repo):
    bad = repo / ".hop" / "pack-bad.json"
    bad.parent.mkdir(exist_ok=True)
    bad.write_text("{ not json")
    s = _continuation(repo, bad.with_suffix(".md"))
    s.title = "You are taking over a coding session that another AI agent had to stop"
    pack = build_pack(repo, s)
    assert pack.parent_pack is None
    assert pack.facts.goal == ""


def test_missing_parent_still_uses_a_real_user_message_as_goal(repo):
    s = _continuation(repo, _lost_parent(repo), msg("user", Y))
    s.title = " ".join(bootstrap_prompt(_lost_parent(repo)).split())[:80]
    assert build_pack(repo, s).facts.goal == Y


def test_missing_parent_keeps_a_title_that_is_not_from_the_bootstrap(repo):
    s = _continuation(repo, _lost_parent(repo))
    s.title = "Refactor the parser"
    assert build_pack(repo, s).facts.goal == "Refactor the parser"


# ------------------------------------------------------------------ not a relay: unchanged


def test_a_session_without_a_bootstrap_keeps_the_title_fallback(repo):
    s = Session(agent="claude", session_id="n")
    s.title = "Title only"
    s.messages = [msg("assistant", "hello")]
    assert build_pack(repo, s).facts.goal == "Title only"


def test_a_session_without_a_bootstrap_uses_its_first_user_message(repo):
    s = Session(agent="claude", session_id="n")
    s.messages = [msg("user", "Build the exporter")]
    assert build_pack(repo, s).facts.goal == "Build the exporter"


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("改做 X", "redirect"),
        ("instead do X", "redirect"),
        ("Instead, do X.", "redirect"),
        ("改为做文档", "redirect"),
        ("Do the docs instead.", "redirect"),
    ],
)
def test_direction_change_phrases_are_recognised(text, kind):
    assert classify(text) == kind
