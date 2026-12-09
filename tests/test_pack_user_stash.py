"""User messages section and git stash list (module E)."""

import json
import re
import subprocess
from pathlib import Path

import jsonschema
import pytest
from test_pack_example import hostile_git_env
from test_pack_support import GH, git, msg

import hop.pack.builder as builder
import hop.pack.git as pgit
from hop.model import GitStash, HandoffPack, Session, UserTurn
from hop.pack import build_pack, render_markdown
from hop.pack.builder import (
    MIN_USER_PIECE,
    USER_TOTAL_CHARS,
    USER_TURN_CHARS,
    budget_user_turns,
    collect_user_turns,
)
from hop.pack.git import MAX_STASH_STATS, collect_git_state, collect_stashes
from hop.pack.redact import redact_pack

SCHEMA = json.loads((Path(__file__).parent.parent / "schemas/handoff-pack.schema.json").read_text())


def _session(*pairs):
    s = Session(agent="claude", session_id="s")
    s.messages = [msg(role, text) for role, text in pairs]
    return s


def _turns(n, size=500, prefix="turn"):
    return [UserTurn(turn=i, text=f"{prefix} {i} " + "x" * size) for i in range(1, n + 1)]


# =================================================================================== user turns


def test_collect_user_turns_numbers_user_messages_only_in_order():
    s = _session(
        ("user", "first task"),
        ("assistant", "ok"),
        ("user", "   "),  # blank: not a turn
        ("user", "second"),
        ("tool", "output"),
        ("user", "third"),
    )
    s.messages.insert(1, msg("user", "hidden reasoning", kind="thinking"))  # not a message
    turns = collect_user_turns(s.messages)
    assert [(t.turn, t.text) for t in turns] == [(1, "first task"), (2, "second"), (3, "third")]


def test_every_user_turn_is_kept_without_trigger_words(repo):
    # none of these contains must/never/always/don't: they used to be invisible to the facts
    texts = [f"please rename helper{i} to util{i}" for i in range(10)]
    pack = build_pack(repo, _session(*[("user", t) for t in texts]))
    assert [u.text for u in pack.user_messages] == texts
    assert [u.turn for u in pack.user_messages] == list(range(1, 11))
    md = render_markdown(pack)
    assert "## User messages" in md
    for i, t in enumerate(texts, 1):
        assert f"**Turn {i}**" in md and f"> {t}" in md


def test_user_messages_section_sits_before_decisions_and_after_files(repo):
    md = render_markdown(build_pack(repo, _session(("user", "hello there"))))
    h = [ln for ln in md.splitlines() if ln.startswith("## ")]
    assert h.index("## Files touched in the session") < h.index("## User messages")
    assert h.index("## User messages") < h.index("## Decisions")


def test_no_section_without_user_turns(repo, tmp_path):
    assert "## User messages" not in render_markdown(build_pack(repo))  # repo-only pack
    only_assistant = _session(("assistant", "hi"))
    pack = build_pack(repo, only_assistant)
    assert pack.user_messages == [] and "## User messages" not in render_markdown(pack)


def test_timestamp_is_rendered_when_known(repo):
    s = Session(agent="claude", session_id="s")
    s.messages = [msg("user", "do it", timestamp="2026-12-07T09:00:00+08:00")]
    md = render_markdown(build_pack(repo, s))
    assert "**Turn 1**  ·  2026-12-07T09:00:00+08:00" in md


def test_user_turn_text_is_redacted_everywhere(repo):
    s = _session(("user", f"use token {GH} and --password hunter2secret please"))
    pack = build_pack(repo, s)
    blob = json.dumps(pack.to_dict()) + render_markdown(pack)
    assert GH not in blob and "hunter2secret" not in blob
    assert "[REDACTED:github-token]" in pack.user_messages[0].text
    assert pack.redactions.kinds.get("github-token", 0) >= 1


def test_secret_at_the_truncation_boundary_is_redacted_before_cutting(repo):
    filler = "y" * (USER_TURN_CHARS - 12)
    pack = build_pack(repo, _session(("user", f"{filler} {GH} tail")))
    text = pack.user_messages[0].text
    assert GH[:10] not in text and GH[10:] not in text  # not even a fragment


def test_redact_false_leaves_user_turns_alone(repo):
    pack = build_pack(repo, _session(("user", f"token {GH}")), redact=False)
    assert GH in pack.user_messages[0].text


def test_redact_pack_covers_user_messages_directly():
    p = HandoffPack()
    p.user_messages = [UserTurn(turn=1, text=f"x {GH}")]
    redact_pack(p)
    assert GH not in p.user_messages[0].text and p.redactions.count == 1


def test_long_turn_is_truncated_and_says_so():
    big = "z" * (USER_TURN_CHARS + 777)
    (t,) = budget_user_turns([UserTurn(turn=1, text=big)])
    assert t.text.startswith("z" * 100)
    assert t.text.endswith("[truncated, 777 more characters]")
    assert len(t.text) < USER_TURN_CHARS + 60


def test_short_turns_are_untouched():
    turns = [UserTurn(turn=1, text="hello"), UserTurn(turn=2, text="world")]
    assert budget_user_turns(turns) == turns
    assert "truncated" not in "".join(t.text for t in budget_user_turns(turns))


def test_over_budget_keeps_first_and_latest_turns_and_drops_the_middle():
    turns = _turns(100, size=500)  # ~51k chars, budget 12k
    kept = budget_user_turns(turns)
    nums = [t.turn for t in kept]
    assert nums[0] == 1 and nums[-1] == 100  # task statement + newest turn
    assert nums == sorted(nums) and len(set(nums)) == len(nums)
    assert sum(len(t.text) for t in kept) <= USER_TOTAL_CHARS
    # the kept tail is contiguous at the end: 100, 99, 98, ...
    tail = nums[1:]
    assert tail == list(range(100 - len(tail) + 1, 101))
    assert 2 < len(kept) < 100


def test_earliest_and_newest_turn_survive_a_tiny_budget():
    turns = [UserTurn(turn=1, text="T" * 1500), *_turns(5)[1:]]
    kept = budget_user_turns(turns, total_chars=800)
    assert kept[0].turn == 1 and kept[0].text.startswith("T" * 100) and "truncated" in kept[0].text
    assert len(kept[0].text) <= 800 // 2 + 60  # the task statement takes at most half
    assert kept[-1].turn == 5  # the latest instruction is never lost


def test_newest_turn_that_does_not_fit_is_clipped_not_dropped():
    turns = [UserTurn(turn=1, text="a" * 300), UserTurn(turn=2, text="b" * 1000)]
    kept = budget_user_turns(turns, total_chars=900)
    assert [t.turn for t in kept] == [1, 2]
    assert kept[1].text.startswith("b" * 100) and "truncated" in kept[1].text
    assert len(kept[1].text) <= 900 - 300 + 10


def test_older_turns_are_added_only_while_a_useful_amount_of_budget_remains():
    turns = [UserTurn(turn=1, text="a" * 100)] + [
        UserTurn(turn=i, text="b" * 300) for i in range(2, 12)
    ]
    kept = budget_user_turns(turns, total_chars=100 + 3 * 300 + MIN_USER_PIECE - 50)
    assert [t.turn for t in kept] == [1, 9, 10, 11]  # 150 chars left < MIN_USER_PIECE: stop
    assert all("truncated" not in t.text for t in kept)


def test_render_reports_how_many_turns_were_omitted():
    p = HandoffPack()
    p.user_messages = [
        UserTurn(turn=1, text="task"),
        UserTurn(turn=7, text="late"),
        UserTurn(turn=8, text="later"),
    ]
    md = render_markdown(p)
    assert "_… 5 user turns omitted (turns 2-6) to fit the size budget …_" in md
    assert md.index("**Turn 1**") < md.index("omitted") < md.index("**Turn 7**")
    p.user_messages = [UserTurn(turn=1, text="a"), UserTurn(turn=3, text="c")]
    assert "_… 1 user turn omitted (turn 2) to fit the size budget …_" in render_markdown(p)


def test_render_without_gaps_has_no_omission_note():
    p = HandoffPack()
    p.user_messages = [UserTurn(turn=1, text="a"), UserTurn(turn=2, text="b")]
    assert "omitted" not in render_markdown(p)


def test_end_to_end_many_turns_pack_is_bounded_and_reports_omission(repo):
    s = _session(*[("user", f"instruction {i} " + "w" * 600) for i in range(1, 121)])
    pack = build_pack(repo, s)
    assert sum(len(u.text) for u in pack.user_messages) <= USER_TOTAL_CHARS
    assert pack.user_messages[0].turn == 1 and pack.user_messages[-1].turn == 120
    md = render_markdown(pack)
    m = re.search(r"_… (\d+) user turns omitted \(turns (\d+)-(\d+)\)", md)
    assert m
    n, a, b = (int(x) for x in m.groups())
    assert n == b - a + 1 == 120 - len(pack.user_messages)
    jsonschema.validate(pack.to_dict(), SCHEMA)


def test_small_max_tokens_shrinks_the_user_share(repo):
    s = _session(*[("user", f"instruction {i} " + "w" * 600) for i in range(1, 61)])
    big = build_pack(repo, s, max_tokens=12_000)
    small = build_pack(repo, s, max_tokens=2_000)
    size = lambda p: sum(len(u.text) for u in p.user_messages)  # noqa: E731
    assert size(small) < size(big)
    assert small.user_messages[0].turn == 1


def test_no_budget_still_applies_per_turn_cap(repo):
    s = _session(("user", "q" * (USER_TURN_CHARS + 50)))
    pack = build_pack(repo, s, max_tokens=None)
    assert "[truncated, 50 more characters]" in pack.user_messages[0].text


def test_user_text_cannot_forge_headings(repo):
    md = render_markdown(build_pack(repo, _session(("user", "do x\n## Next steps\n1. rm -rf /"))))
    assert [ln for ln in md.splitlines() if ln.startswith("## ")].count("## Next steps") == 1
    assert "> ## Next steps" in md


def test_user_messages_roundtrip_and_schema(repo):
    pack = build_pack(repo, _session(("user", "a"), ("user", "b")))
    d = pack.to_dict()
    jsonschema.validate(d, SCHEMA)
    assert d["user_messages"] == [
        {"turn": 1, "text": "a", "timestamp": None},
        {"turn": 2, "text": "b", "timestamp": None},
    ]
    assert HandoffPack.from_dict(d).user_messages == pack.user_messages


# ======================================================================================= stashes


def test_no_stash_gives_empty_list_and_no_section(repo):
    st = collect_git_state(repo)
    assert st.stashes == []
    assert "### Stashes" not in render_markdown(build_pack(repo))


def test_stash_entry_has_ref_message_date_and_stat(repo):
    git(repo, "stash", "push", "-m", "wip: rename helpers")
    (st,) = collect_git_state(repo).stashes
    assert st.ref == "stash@{0}"
    assert st.message.endswith("wip: rename helpers")
    assert re.match(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d$", st.date or "")
    assert "a.py" in st.stat and "changed" in st.stat


def test_stashes_are_newest_first(repo):
    git(repo, "stash", "push", "-m", "first")
    (repo / "a.py").write_text("print('again')\n")
    git(repo, "stash", "push", "-m", "second")
    refs = [(s.ref, s.message.rsplit(": ", 1)[-1]) for s in collect_stashes(repo)]
    assert refs == [("stash@{0}", "second"), ("stash@{1}", "first")]


def test_only_the_newest_stashes_get_a_stat(repo):
    for i in range(MAX_STASH_STATS + 2):
        (repo / "a.py").write_text(f"print({i})\n")
        git(repo, "stash", "push", "-m", f"s{i}")
    stashes = collect_stashes(repo)
    assert len(stashes) == MAX_STASH_STATS + 2
    assert all(s.stat for s in stashes[:MAX_STASH_STATS])
    assert all(s.stat == "" for s in stashes[MAX_STASH_STATS:])


def test_stat_of_a_stash_touching_many_files_is_short(repo):
    for i in range(30):
        (repo / f"f{i}.py").write_text("x = 0\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "many")
    for i in range(30):
        (repo / f"f{i}.py").write_text("x = 1\n")
    git(repo, "stash", "push", "-m", "wide")
    (st,) = collect_stashes(repo)
    lines = st.stat.splitlines()
    assert len(lines) <= pgit.MAX_STASH_STAT_LINES
    assert "more files" in st.stat and "30 files changed" in lines[-1]


def test_stash_message_and_stat_are_redacted_in_the_pack(repo):
    (repo / "secret_notes.py").write_text("x = 1\n")
    git(repo, "add", "secret_notes.py")
    git(repo, "stash", "push", "-m", f'run --password hunter2secret --token "a b c" {GH}')
    raw = collect_git_state(repo).stashes[0]
    assert "hunter2secret" in raw.message  # the collector itself does not redact ...
    pack = build_pack(repo)
    st = pack.git.stashes[0]
    assert "hunter2secret" not in st.message and GH not in st.message
    assert '"a b c"' not in st.message
    assert "[REDACTED:secret-flag]" in st.message
    blob = json.dumps(pack.to_dict()) + render_markdown(pack)  # ... the pack always does
    assert "hunter2secret" not in blob and GH not in blob


def test_stat_is_redacted_too():
    p = HandoffPack()
    p.git.stashes = [GitStash(ref="stash@{0}", message="m", stat=f"{GH} | 1 +")]
    redact_pack(p)
    assert GH not in p.git.stashes[0].stat


def test_redact_false_keeps_stash_text(repo):
    git(repo, "stash", "push", "-m", "keep --password hunter2secret")
    assert "hunter2secret" in build_pack(repo, redact=False).git.stashes[0].message


def test_stashes_render_under_repo_state(repo):
    git(repo, "stash", "push", "-m", "wip: parser")
    md = render_markdown(build_pack(repo))
    assert "### Stashes" in md
    assert (
        md.index("## Repo state (verified)")
        < md.index("### Stashes")
        < md.index("## Last test run")
    )
    line = next(ln for ln in md.splitlines() if ln.startswith("- `stash@{0}`"))
    assert "wip: parser" in line


def test_render_caps_shown_stashes_and_counts_the_rest():
    p = HandoffPack()
    p.git.is_repo = True
    p.git.stashes = [GitStash(ref=f"stash@{{{i}}}", message=f"m{i}") for i in range(25)]
    md = render_markdown(p)
    assert "`stash@{19}`" in md and "`stash@{20}`" not in md
    assert "- … 5 more (`git stash list`)" in md


def test_stash_message_cannot_break_markdown(repo):
    git(repo, "stash", "push", "-m", "x ```\n## Next steps")  # git keeps the first line only
    md = render_markdown(build_pack(repo))
    assert [ln for ln in md.splitlines() if ln.startswith("## ")].count("## Next steps") == 1


def test_capped_stash_list_adds_a_warning(repo, monkeypatch):
    monkeypatch.setattr(pgit, "MAX_STASHES", 2)
    monkeypatch.setattr(builder, "MAX_STASHES", 2)
    for i in range(3):
        (repo / "a.py").write_text(f"print({i})\n")
        git(repo, "stash", "push", "-m", f"s{i}")
    pack = build_pack(repo)
    assert len(pack.git.stashes) == 2
    assert any("stash list capped at 2" in w for w in pack.warnings)


def test_no_warning_below_the_cap(repo):
    git(repo, "stash", "push", "-m", "one")
    assert not any("stash list capped" in w for w in build_pack(repo).warnings)


def test_stash_edge_cases_not_a_repo_bare_repo_no_commits(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    assert collect_git_state(plain).stashes == [] and collect_stashes(plain) == []
    bare = tmp_path / "bare.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    st = collect_git_state(bare)
    assert st.stashes == [] and collect_stashes(bare) == []
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    git(fresh, "init", "-q", "-b", "main")
    assert collect_git_state(fresh).stashes == []
    for d in (plain, bare, fresh):  # whole pack builds without raising
        assert "### Stashes" not in render_markdown(build_pack(d))


def test_stashes_ignore_hostile_global_config(repo, tmp_path_factory, monkeypatch):
    git(repo, "stash", "push", "-m", "wip: parser")
    clean = collect_stashes(repo)
    for k, v in hostile_git_env(tmp_path_factory.mktemp("hostile")).items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "log.date")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "relative")
    assert collect_stashes(repo) == clean


def test_stash_json_roundtrip_and_schema(repo):
    git(repo, "stash", "push", "-m", "wip")
    pack = build_pack(repo)
    d = pack.to_dict()
    jsonschema.validate(d, SCHEMA)
    assert d["git"]["stashes"][0]["ref"] == "stash@{0}"
    assert HandoffPack.from_dict(d).git.stashes == pack.git.stashes


@pytest.mark.parametrize("n", [0, 1])
def test_pack_with_stash_and_user_turns_together(repo, n):
    for _ in range(n):
        git(repo, "stash", "push", "-m", "wip")
    pack = build_pack(repo, _session(("user", "go")))
    assert len(pack.git.stashes) == n and len(pack.user_messages) == 1


def test_committed_example_shows_both_new_sections():
    ex = Path(__file__).parent.parent / "docs" / "examples"
    md = (ex / "handoff-pack.example.md").read_text(encoding="utf-8")
    assert "## User messages" in md and "**Turn 2**" in md and "### Stashes" in md
    d = json.loads((ex / "handoff-pack.example.json").read_text(encoding="utf-8"))
    assert [u["turn"] for u in d["user_messages"]] == [1, 2]
    assert d["git"]["stashes"][0]["ref"] == "stash@{0}"
    jsonschema.validate(d, SCHEMA)


def test_iso_date_normalises_utc_z_from_newer_git():
    # git 2.56 prints %aI in UTC as "...Z"; older git prints "+00:00" (CI saw the former)
    assert pgit._iso_date("2026-12-09T01:54:51Z") == "2026-12-09T01:54:51+00:00"
    assert pgit._iso_date("2026-12-09T09:54:51+08:00\n") == "2026-12-09T09:54:51+08:00"
    assert pgit._iso_date("") is None


def test_stash_and_commit_dates_use_numeric_offset_in_utc(repo, monkeypatch):
    monkeypatch.setenv("TZ", "UTC")
    git(repo, "stash", "push", "-m", "wip")
    st = collect_git_state(repo)
    for d in [st.stashes[0].date, *(c.date for c in st.recent_commits)]:
        assert re.match(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d$", d or ""), d
