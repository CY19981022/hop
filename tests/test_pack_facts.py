from test_pack_support import call, msg, session_from_claude_fixture

from hop.model import Session, SessionFacts
from hop.pack.facts import clip_facts, extract_facts, refine_facts, refiner_transcript


def S(*messages):
    return Session(agent="claude", session_id="s", messages=list(messages))


def test_goal_is_first_substantive_user_message_skipping_noise():
    s = S(
        msg("user", "<environment_context>cwd=/x</environment_context>"),
        msg("user", "ok"),
        msg("user", "Add retry to the HTTP client"),
        msg("user", "also log each retry"),
    )
    assert extract_facts(s).goal == "Add retry to the HTTP client"


def test_goal_falls_back_to_title_then_empty():
    s = Session(agent="x", session_id="1", title="Fix thing")
    assert extract_facts(s).goal == "Fix thing"
    assert extract_facts(Session(agent="x", session_id="1")).goal == ""


def test_decisions_with_rationale_and_user_directives():
    s = S(
        msg("user", "Refactor the cache layer. Never add a new dependency."),
        msg(
            "assistant",
            "I'll use functools.lru_cache instead of a custom dict because it is thread safe.\n"
            "Looking at the code now.",
        ),
    )
    f = extract_facts(s)
    texts = [d.text for d in f.decisions]
    assert any("lru_cache" in t for t in texts)
    d = next(d for d in f.decisions if "lru_cache" in d.text)
    assert d.rationale and "thread safe" in d.rationale
    assert any(d.rationale == "user instruction" and "Never add" in d.text for d in f.decisions)
    assert not any("Looking at the code" in t for t in texts)


def test_failed_attempts_from_failing_tool_calls_and_prose():
    s = S(
        msg(
            "assistant",
            "Trying the mock approach.",
            tool_calls=[
                call(
                    "Bash", "ImportError: no module named foo", command="python x.py", exit_code=1
                ),
                call("Bash", "ok", command="ls", exit_code=0),
            ],
        ),
        msg("assistant", "The monkeypatch approach didn't work because the import is cached."),
    )
    f = extract_facts(s)
    labels = [a.text for a in f.failed_attempts]
    assert "Bash: python x.py" in labels
    assert not any(t.split(": ")[-1] == "ls" for t in labels)
    assert next(a for a in f.failed_attempts if a.text.startswith("Bash:")).reason.startswith(
        "ImportError"
    )
    prose = next(a for a in f.failed_attempts if "monkeypatch" in a.text)
    assert prose.reason and "import is cached" in prose.reason


def test_failed_command_that_later_succeeds_is_not_a_failed_attempt():
    s = S(
        msg(
            "assistant",
            "",
            tool_calls=[
                call("Bash", "boom", command="make build", exit_code=2),
                call("Bash", "fine", command="make build", exit_code=0),
            ],
        )
    )
    assert extract_facts(s).failed_attempts == []


def test_repeated_failure_is_collapsed_with_count():
    fail = call("Bash", "FAILED", command="pytest", exit_code=1)
    s = S(msg("assistant", "", tool_calls=[fail, fail]))
    (fa,) = extract_facts(s).failed_attempts
    assert fa.text == "Bash: pytest (x2)"


def test_next_steps_from_todo_tool_headings_checklists_and_cues():
    todos = call(
        "TodoWrite",
        todos=[
            {"content": "Write migration", "status": "completed"},
            {"content": "Update docs", "status": "pending"},
            {"content": "Fix flaky test", "status": "in_progress"},
        ],
    )
    s = S(
        msg("assistant", "Done with part one.", tool_calls=[todos]),
        msg(
            "assistant",
            "Status.\n\nNext steps:\n- Add changelog entry\n- Bump version\n\n"
            "- [ ] Tag release\n- [x] Already done\n\n"
            "```\n- not a step inside code\n```\nWe still need to handle Windows paths.",
        ),
    )
    steps = extract_facts(s).next_steps
    assert steps[0] == "Update docs" and steps[1] == "(in progress) Fix flaky test"
    assert "Add changelog entry" in steps and "Bump version" in steps and "Tag release" in steps
    assert any("Windows paths" in x for x in steps)
    assert not any(
        "Already done" in x or "not a step" in x or "Write migration" in x for x in steps
    )


def test_codex_update_plan_shape():
    plan = call("update_plan", plan=[{"step": "Port parser", "status": "pending"}])
    s = S(msg("assistant", "x", tool_calls=[plan]))
    assert extract_facts(s).next_steps == ["Port parser"]


def test_open_questions_only_from_recent_assistant_messages():
    s = S(
        msg("assistant", "Should the cache be per-process or shared across workers?"),
        msg("assistant", "Working on it."),
    )
    assert extract_facts(s).open_questions == [
        "Should the cache be per-process or shared across workers?"
    ]


def test_chinese_cues():
    s = S(
        msg("user", "修复解析器的时区问题"),
        msg("assistant", "我决定改用 fromisoformat，因为它支持偏移量。\n下一步：补充单元测试。"),
    )
    f = extract_facts(s)
    assert f.goal == "修复解析器的时区问题"
    assert any("fromisoformat" in d.text for d in f.decisions)
    assert any("补充单元测试" in n for n in f.next_steps)


def test_never_raises_on_odd_sessions():
    s = S(msg("assistant", ""), msg("user", "   "), msg("assistant", "```\nunterminated"))
    assert extract_facts(s) == SessionFacts()
    bad = call("TodoWrite", todos="not a list")
    assert extract_facts(S(msg("assistant", "x", tool_calls=[bad]))).next_steps == []


def test_clip_facts_limits_lengths():
    f = SessionFacts(goal="g" * 5000, next_steps=["n" * 1000])
    clip_facts(f, goal_chars=100, item_chars=50)
    assert len(f.goal) == 100 and len(f.next_steps[0]) == 50 and f.next_steps[0].endswith("…")


def test_fixture_scenario_facts(fixtures):
    f = extract_facts(session_from_claude_fixture(fixtures))
    assert "test_parse_due_date" in f.goal
    assert any("astimezone(timezone.utc)" in d.text for d in f.decisions)


# ---- optional LLM refinement hook (never calls a real model) --------------------------------


def test_refiner_off_by_default_and_receives_redacted_transcript():
    s = S(msg("user", "my key is AKIAIOSFODNN7EXAMPLE and DATABASE_PASSWORD=hunter2hunter2"))
    from hop.pack.redact import Redactor

    seen = {}

    def fake_llm(facts: SessionFacts, transcript: str) -> SessionFacts:
        seen["t"] = transcript
        facts.next_steps = ["from llm"]
        return facts

    base = extract_facts(s)
    same, notes = refine_facts(base, "x", None)
    assert same is base and notes == []
    out, notes = refine_facts(base, refiner_transcript(s, Redactor().redact), fake_llm)
    assert out.next_steps == ["from llm"] and notes
    assert "AKIAIOSFODNN7EXAMPLE" not in seen["t"] and "hunter2hunter2" not in seen["t"]


def test_bad_refiner_is_ignored():
    base = SessionFacts(goal="g")

    def boom(f, t):
        raise RuntimeError("network down")

    out, notes = refine_facts(base, "", boom)
    assert out == base and "failed" in notes[0]
    out, notes = refine_facts(base, "", lambda f, t: "garbage")  # type: ignore[arg-type,return-value]
    assert out == base and "invalid" in notes[0]
