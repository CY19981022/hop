"""Conversation tail selected by character budget (module E)."""

from hop.model import Message
from hop.pack.builder import (
    TAIL_BUDGET_CHARS,
    TAIL_OTHER_CHARS,
    TAIL_USER_CHARS,
    select_tail,
)


def _m(role, text, kind="message"):
    return Message(role=role, text=text, kind=kind)


def test_short_conversation_is_kept_whole_in_order():
    msgs = [_m("user", "do the thing"), _m("assistant", "ok"), _m("user", "and then?")]
    tail = select_tail(msgs)
    assert [(m.role, m.text) for m in tail] == [
        ("user", "do the thing"),
        ("assistant", "ok"),
        ("user", "and then?"),
    ]


def test_more_than_six_short_messages_are_all_kept():
    msgs = [_m("user" if i % 2 == 0 else "assistant", f"m{i}") for i in range(12)]
    assert len(select_tail(msgs)) == 12  # no fixed count of 6 any more


def test_non_message_kinds_and_blank_messages_are_ignored():
    msgs = [
        _m("assistant", "thinking...", kind="thinking"),
        _m("user", "   "),
        _m("user", "real prompt"),
    ]
    assert [m.text for m in select_tail(msgs)] == ["real prompt"]


def test_assistant_and_tool_output_is_compressed_but_user_is_not():
    long_user = "u" * 1200
    long_assistant = "a" * 5000
    tail = select_tail(
        [_m("user", long_user), _m("assistant", long_assistant), _m("tool", "t" * 900)]
    )
    by_role = {m.role: m.text for m in tail}
    assert by_role["user"] == long_user
    assert len(by_role["assistant"]) <= TAIL_OTHER_CHARS and by_role["assistant"].endswith("…")
    assert len(by_role["tool"]) <= TAIL_OTHER_CHARS


def test_very_long_user_message_is_truncated_to_its_own_cap():
    tail = select_tail([_m("user", "u" * (TAIL_USER_CHARS + 500))])
    assert len(tail[0].text) <= TAIL_USER_CHARS and tail[0].text.endswith("…")


def test_budget_prefers_user_turns_over_older_assistant_chatter():
    # newest: a user message; older: many assistant messages that would eat the budget;
    # oldest: the original user task, which must survive because user turns are preferred
    msgs = [_m("user", "ORIGINAL TASK " + "x" * 1000)]
    msgs += [_m("assistant", f"chatter {i} " + "y" * 280) for i in range(40)]
    msgs += [_m("user", "latest instruction " + "z" * 1000)]
    tail = select_tail(msgs)
    texts = [m.text for m in tail]
    assert any(t.startswith("ORIGINAL TASK") for t in texts)
    assert any(t.startswith("latest instruction") for t in texts)
    assert sum(len(t) for t in texts) <= TAIL_BUDGET_CHARS + TAIL_USER_CHARS


def test_total_budget_is_respected_for_user_messages():
    msgs = [_m("user", f"turn {i} " + "x" * 1400) for i in range(20)]
    tail = select_tail(msgs)
    assert sum(len(m.text) for m in tail) <= TAIL_BUDGET_CHARS
    # the newest user turns are the ones kept
    assert tail[-1].text.startswith("turn 19")
