import pytest
from f_resume_watch_support import isolated_agent_home, timeout_guard  # noqa: F401

from hop.limits import detect_limit


@pytest.mark.parametrize(
    ("agent", "text"),
    [
        ("claude", "You've hit your session limit · resets 5:20pm (Asia/Singapore)"),
        ("claude", "You've hit your weekly limit · resets 12pm (Asia/Jerusalem)"),
        ("claude", "You've hit your 5-hour limit · resets 4:10am (America/Chicago)"),
        ("claude", "Claude AI usage limit reached|1760000000"),
        ("codex", "You've hit your usage limit. Upgrade to Pro or try again at 3:42 PM."),
        ("codex", "You\u2019ve hit your usage limit. Try again at Dec 7th, 2026 3:42 PM."),
        ("gemini", "status 429 RESOURCE_EXHAUSTED"),
        ("gemini", "You have exhausted your capacity on this model."),
        ("gemini", "You have exhausted your daily quota on this model."),
        ("opencode", "Rate limit exceeded"),
    ],
)
def test_detects(agent, text):
    ev = detect_limit(agent, text)
    assert ev is not None and ev.agent == agent


@pytest.mark.parametrize("agent", ["claude", "codex", "gemini", "opencode"])
def test_ignores_normal_output(agent):
    assert detect_limit(agent, "All 15 tests passed in 0.4s") is None


# --------------------------------------------------------------------------- module F additions
import json  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402

from hop.launch import bootstrap_prompt  # noqa: E402
from hop.limits import (  # noqa: E402
    LimitState,
    detect_any,
    detect_limit_record,
    parse_resets_at,
    scan_log_text,
    strip_ansi,
)
from hop.model import LimitEvent  # noqa: E402

NOW = datetime(2026, 12, 8, 6, 0, tzinfo=timezone.utc)  # 14:00 Asia/Shanghai


def test_bootstrap_prompt_never_looks_like_a_limit(tmp_path):
    assert detect_any(bootstrap_prompt(tmp_path / ".hop" / "pack.md")) is None


def test_ansi_is_stripped_before_matching():
    text = "\x1b[31mYou've hit your\x1b[0m session limit \x1b]0;title\x07· resets 5pm"
    assert "\x1b" not in strip_ansi(text)
    assert detect_limit("claude", text) is not None


def test_claude_structured_record():
    rec = {
        "type": "assistant",
        "timestamp": "2026-12-08T05:00:00Z",
        "error": "rate_limit",
        "isApiErrorMessage": True,
        "apiError": "usage_limit_reached",
        "quotaLimits": {"status": "rejected", "resetsAt": 1796640000, "rateLimitType": "five_hour"},
        "message": {
            "model": "<synthetic>",
            "content": [{"type": "text", "text": "You've hit your session limit · resets 5:20pm"}],
        },
    }
    ev = detect_limit_record("claude", rec)
    assert ev and ev.window == "five_hour"
    assert ev.resets_at == datetime.fromtimestamp(1796640000, tz=timezone.utc).isoformat()
    # other API errors are not limits
    other = {**rec, "apiError": "server_error", "quotaLimits": None}
    other["message"] = {"content": [{"type": "text", "text": "Internal server error"}]}
    assert detect_limit_record("claude", other) is None


def test_codex_structured_record():
    rec = {
        "timestamp": "2026-12-08T05:00:00Z",
        "type": "event_msg",
        "payload": {
            "type": "error",
            "message": "You\u2019ve hit your usage limit. Try again later.",
            "codex_error_info": "usage_limit_exceeded",
        },
    }
    assert detect_limit_record("codex", rec).agent == "codex"
    rec["payload"] = {
        "type": "error",
        "message": "stream disconnected",
        "codex_error_info": "other",
    }
    assert detect_limit_record("codex", rec) is None


def test_gemini_and_opencode_records():
    g = {"id": "m9", "type": "error", "content": "[API Error: 429 RESOURCE_EXHAUSTED quota]"}
    assert detect_limit_record("gemini", g).agent == "gemini"
    assert (
        detect_limit_record("gemini", {"type": "gemini", "content": "RESOURCE_EXHAUSTED"}) is None
    )
    o = {
        "role": "assistant",
        "error": {"name": "APIError", "data": {"message": "x", "statusCode": 429}},
    }
    assert detect_limit_record("opencode", o).agent == "opencode"
    o2 = {"error": {"name": "MessageAbortedError", "data": {"message": "aborted"}}}
    assert detect_limit_record("opencode", o2) is None


@pytest.mark.parametrize("bad", [None, 3, "x", [], {"type": "assistant", "message": 5}])
def test_records_never_raise(bad):
    for agent in ("claude", "codex", "gemini", "opencode"):
        assert detect_limit_record(agent, bad) is None


def test_scan_log_text_mixed_and_truncated():
    good = json.dumps({"type": "event_msg", "payload": {"type": "agent_message", "message": "hi"}})
    lim = json.dumps(
        {
            "type": "event_msg",
            "payload": {"type": "error", "codex_error_info": "usage_limit_exceeded"},
        }
    )
    assert scan_log_text("codex", good + "\n" + '{"type": "event_m') is None
    assert scan_log_text("codex", good + "\n" + lim + "\n").agent == "codex"
    # a JSON record that merely *mentions* limit text in normal output is not a limit
    quoting = json.dumps(
        {
            "type": "event_msg",
            "payload": {
                "type": "agent_message",
                "message": "I grepped for 'You've hit your usage limit'",
            },
        }
    )
    assert scan_log_text("codex", quoting) is None
    assert scan_log_text("gemini", "plain text: RESOURCE_EXHAUSTED\n").agent == "gemini"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Claude AI usage limit reached|1796731200", "2026-12-08T12:00:00+00:00"),
        (
            "You've hit your session limit · resets 5:20pm (Asia/Shanghai)",
            "2026-12-08T09:20:00+00:00",
        ),
        ("You've hit your weekly limit · resets 12pm (UTC)", "2026-12-08T12:00:00+00:00"),
        ("resets 1am (Asia/Shanghai)", "2026-12-08T17:00:00+00:00"),  # next occurrence
        ("rate limited, retry in 30s", "2026-12-08T06:00:30+00:00"),
        ("Try again later.", None),
        ("", None),
    ],
)
def test_parse_resets_at(text, expected):
    assert parse_resets_at(text, now=NOW) == expected


def test_state_roundtrip_and_cooldown(tmp_path):
    st = LimitState.for_cwd(tmp_path)
    ev = LimitEvent(agent="claude", message="limit", resets_at="2026-12-08T09:20:00+00:00")
    st.mark_limited(ev, now=NOW)
    st.mark_limited(LimitEvent(agent="codex", message="x"), now=NOW, cooldown=timedelta(minutes=10))
    st.record_relay("claude", "codex", now=NOW)
    st.save()
    assert (tmp_path / ".hop" / ".gitignore").read_text() == "*\n"
    st2 = LimitState.for_cwd(tmp_path)
    assert st2.is_limited("claude", now=NOW)
    assert st2.is_limited("codex", now=NOW + timedelta(minutes=9))
    assert not st2.is_limited("codex", now=NOW + timedelta(minutes=11))
    assert not st2.is_limited("claude", now=NOW + timedelta(hours=4))
    assert not st2.is_limited("gemini", now=NOW)
    assert st2.relays_since(NOW - timedelta(seconds=1)) == 1


def test_state_tolerates_garbage(tmp_path):
    p = tmp_path / ".hop" / "limits.json"
    p.parent.mkdir()
    p.write_text("{not json")
    assert LimitState.load(p).limited == {}
    p.write_text(json.dumps({"limited": {"claude": 5}, "relays": [1, {"to": "x"}]}))
    st = LimitState.load(p)
    assert st.limited == {} and st.relays == [{"to": "x"}]
