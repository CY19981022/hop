"""Deterministic parts of the benchmark harness: no network, no model, no real agent CLI."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from bench import CONDITIONS, report  # noqa: E402
from bench.agents import (  # noqa: E402
    CommandAgent,
    NullAgent,
    OpenCodeAgent,
    OracleAgent,
    get_agent,
    parse_opencode_events,
)
from bench.catalog import load_tasks  # noqa: E402
from bench.conditions import build_handoff, summary_request  # noqa: E402
from bench.runner import run_matrix, run_one, static_summarizer  # noqa: E402
from bench.workspace import materialize  # noqa: E402
from hop.adapters import get_adapter  # noqa: E402

T1 = load_tasks(only=["t01"])[0]
T7 = load_tasks(only=["t07"])[0]

EVENTS = (
    "\n".join(
        json.dumps(e)
        for e in [
            {"type": "step_start", "part": {}},
            {"type": "tool_use", "part": {"tool": "bash"}},
            {
                "type": "step_finish",
                "part": {
                    "tokens": {
                        "total": 100,
                        "input": 60,
                        "output": 10,
                        "reasoning": 5,
                        "cache": {"read": 25},
                    }
                },
            },
            {"type": "tool_use", "part": {"tool": "edit"}},
            {
                "type": "step_finish",
                "part": {
                    "tokens": {
                        "total": 50,
                        "input": 5,
                        "output": 15,
                        "reasoning": 0,
                        "cache": {"read": 30},
                    }
                },
            },
            {"type": "text", "part": {"text": "done"}},
            {"type": "step_finish", "part": {"tokens": {"total": 10, "input": 1, "output": 2}}},
        ]
    )
    + "\nnot json at all\n[1, 2]\n"
)


def test_parse_opencode_events():
    r = parse_opencode_events(EVENTS)
    assert r["steps"] == 3 and r["tool_calls"] == 2 and r["final_text"] == "done"
    assert r["tokens"] == {
        "total": 160,
        "input": 66,
        "output": 27,
        "reasoning": 5,
        "cache_read": 55,
    }


def test_materialize_leaves_wip_uncommitted(tmp_path):
    import subprocess

    work = materialize(T1, tmp_path / "w")
    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=work, capture_output=True, text=True
    ).stdout
    assert status.split() == ["M", "todo/parser.py"]
    clean = materialize(T1, tmp_path / "c", with_wip=False)
    assert "fromisoformat" not in (clean / "todo" / "parser.py").read_text()


def test_conditions_prompts(tmp_path):
    work = materialize(T1, tmp_path / "w")
    none = build_handoff("none", T1, work)
    assert T1.prompt in none.prompt and ".hop" not in none.prompt
    with pytest.raises(ValueError):
        build_handoff("summary", T1, work)
    summ = build_handoff("summary", T1, work, summary="SUMMARY-TEXT")
    assert "SUMMARY-TEXT" in summ.prompt and T1.prompt not in summ.prompt
    hop = build_handoff("hop", T1, work)
    pack = Path(hop.pack_path)
    assert (
        pack.exists()
        and str(pack) in hop.prompt
        and hop.session_source in ("script", "claude-adapter")
    )
    text = pack.read_text()
    assert "## Repo state (verified)" in text and "todo/parser.py" in text and T1.prompt in text
    assert T1.prompt not in hop.prompt  # the agent must open the pack to learn the goal
    with pytest.raises(ValueError):
        build_handoff("bogus", T1, work)


def test_summary_request_contains_transcript():
    req = summary_request(T1)
    assert "tools" in req and T1.prompt in req and "session limit" in req


@pytest.mark.skipif(
    not get_adapter("claude").implemented, reason="claude adapter (module B) not merged yet"
)
def test_hop_condition_reads_native_session_through_claude_adapter(tmp_path):
    work = materialize(T1, tmp_path / "w")
    h = build_handoff("hop", T1, work)
    assert h.session_source == "claude-adapter"
    assert "session limit" in Path(h.pack_path).read_text()


def test_oracle_passes_null_fails_every_condition():
    for cond in CONDITIONS:
        ok = run_one(T7, cond, 0, OracleAgent(), timeout=60, summarize=static_summarizer)
        bad = run_one(T7, cond, 0, NullAgent(), timeout=60, summarize=static_summarizer)
        assert ok["error"] is None and ok["passed"] is True and ok["accept"]["failed"] == 0
        assert bad["error"] is None and bad["passed"] is False and bad["accept"]["failed"] > 0
        assert ok["agent"] == "oracle" and ok["prompt_chars"] > 0
    assert ok["condition"] == "hop" and ok["pack_chars"] > 0


def test_unavailable_agents_become_error_records_not_results():
    for agent in (get_agent("claude"), get_agent("codex"), get_agent("gemini")):
        assert agent.available()[0] is False and "interface only" in agent.available()[1]
        rec = run_one(T7, "none", 0, agent, timeout=5, summarize=static_summarizer)
        assert rec["error"] and "passed" not in rec
    missing = OpenCodeAgent(binary="/nonexistent/opencode")
    assert missing.available()[0] is False
    assert run_one(T7, "none", 0, missing, timeout=5, summarize=static_summarizer)["error"]
    with pytest.raises(KeyError):
        get_agent("nope")


def test_command_agent_from_config_runs_a_real_subprocess(tmp_path):
    cfg = tmp_path / "agent.json"
    cfg.write_text(json.dumps({"name": "echo", "argv": ["sh", "-c", "echo hi", "{workdir}"]}))
    agent = get_agent("ignored", cfg)
    assert isinstance(agent, CommandAgent) and agent.available()[0]
    rec = run_one(T7, "none", 0, agent, timeout=30, summarize=static_summarizer)
    assert rec["error"] is None and rec["passed"] is False and rec["final_text"].strip() == "hi"


def test_command_agent_timeout_is_a_failure_not_an_error(tmp_path):
    agent = CommandAgent(name="slow", argv=["sleep", "5"])
    rec = run_one(T7, "none", 0, agent, timeout=1, summarize=static_summarizer)
    assert rec["timed_out"] is True and rec["passed"] is False and rec["error"] is None


def test_run_matrix_writes_json_and_resumes(tmp_path):
    out = tmp_path / "res"
    seen: list = []
    doc = run_matrix(
        [T7],
        ("none", "hop"),
        2,
        OracleAgent(),
        out,
        workers=2,
        summarize=static_summarizer,
        progress=seen.append,
    )
    assert len(doc["runs"]) == 4 and len(seen) == 4
    assert json.loads((out / "results.json").read_text())["meta"]["agent"] == "oracle"
    assert (out / "logs" / f"{T7.id}.hop.r1.pack.md").exists()  # per-repeat logs do not collide
    again = []
    run_matrix(
        [T7],
        ("none", "hop"),
        2,
        OracleAgent(),
        out,
        summarize=static_summarizer,
        progress=again.append,
    )
    assert again == []  # everything already done
    run_matrix(
        [T7],
        ("none", "hop"),
        3,
        OracleAgent(),
        out,
        summarize=static_summarizer,
        progress=again.append,
    )
    assert len(again) == 2  # only the new repeat


def test_wilson_interval():
    assert report.wilson(0, 0) == (0.0, 0.0)
    lo, hi = report.wilson(5, 10)
    assert 0.23 < lo < 0.24 and 0.76 < hi < 0.77
    lo, hi = report.wilson(10, 10)
    assert 0.72 < lo < 0.73 and hi == 1.0


def _rec(task, cond, passed, cat="session-critical", rep=0, error=None, dur=10.0, tok=1000):
    r = {"task": task, "category": cat, "condition": cond, "rep": rep, "agent": "x", "error": error}
    if not error:
        r.update(
            passed=passed,
            timed_out=False,
            duration_s=dur,
            steps=4,
            tool_calls=3,
            tokens={"total": tok, "input": 100, "output": 50, "reasoning": 10},
        )
    return r


def test_report_aggregation_and_markdown():
    runs = [
        _rec("a", "none", False),
        _rec("a", "hop", True),
        _rec("a", "summary", True),
        _rec("b", "none", True, cat="control"),
        _rec("b", "hop", True, cat="control"),
        _rec("b", "summary", False, cat="control", error="boom"),
    ]
    doc = {
        "runs": runs,
        "meta": {
            "agent": "x",
            "repeats": 1,
            "tasks": ["a", "b"],
            "timeout_s": 5,
            "hop_version": "0",
        },
    }
    s = report.summarize(doc)
    assert (
        s["conditions"]["none"]["all"]["completed"] == 1
        and s["conditions"]["none"]["all"]["n"] == 2
    )
    assert s["conditions"]["hop"]["all"]["rate"] == 1.0
    assert (
        s["conditions"]["summary"]["all"]["n"] == 1 and s["errors"]["summary"] == 1
    )  # error excluded
    assert s["conditions"]["hop"]["control"]["n"] == 1
    assert s["tasks"]["a"] == {"none": "0/1", "summary": "1/1", "hop": "1/1"}
    assert s["conditions"]["none"]["all"]["mean_tokens_io"] == 160
    md = report.render_markdown(doc)
    assert "| hop | 2/2 | 100%" in md and "Small sample" in md and "infrastructure errors" in md
    assert "| a | session-critical | 0/1 | 1/1 | 1/1 |" in md


def test_log_tail_condition_is_raw_and_bounded(tmp_path):
    from bench.conditions import LOG_TAIL_CHARS

    t = load_tasks(only=["t12"])[0]  # long session: only the end of the log fits
    work = materialize(t, tmp_path / "w")
    h = build_handoff("log-tail", t, work)
    assert h.pack_path is None and t.prompt not in h.prompt and ".hop" not in h.prompt
    short = build_handoff("log-tail", T1, materialize(T1, tmp_path / "s"))
    assert T1.prompt in short.prompt  # a short session fits entirely: tail == whole log
    assert "session limit" in h.prompt  # the very end of the log is there
    assert len(h.prompt) < LOG_TAIL_CHARS + 1500


def test_scenarios_and_conditions():
    from bench import SCENARIOS

    assert set(SCENARIOS["summary-unavailable"]) == {"none", "log-tail", "hop"}
    assert "summary" not in SCENARIOS["summary-unavailable"]  # no LLM summary in that scenario
    assert set(SCENARIOS["standard"]) | set(SCENARIOS["summary-unavailable"]) == set(CONDITIONS)


def _status(work):
    import subprocess

    out = subprocess.run(
        ["git", "status", "--porcelain"], cwd=work, capture_output=True, text=True
    ).stdout
    return sorted(out.splitlines())


def test_git_state_tasks_materialize_staged_unstaged_and_conflict(tmp_path):
    t14 = load_tasks(only=["t14"])[0]
    assert _status(materialize(t14, tmp_path / "a")) == [
        "MM shop/money.py",
        "MM tests/test_money.py",
    ]
    t13 = load_tasks(only=["t13"])[0]
    assert "UU pricing/pricing.py" in _status(materialize(t13, tmp_path / "b"))


def test_git_state_clue_is_in_pack_but_not_in_log_tail_or_none_prompt(tmp_path):
    t12 = load_tasks(only=["t12"])[0]
    work = materialize(t12, tmp_path / "w12")
    tail = build_handoff("log-tail", t12, work).prompt
    none = build_handoff("none", t12, work).prompt
    pack = Path(build_handoff("hop", t12, work).pack_path).read_text()
    assert "482113" not in tail and "482113" not in none and "2000-02-29" not in tail
    assert (
        "482113" in pack and "2000-02-29" in pack
    )  # last failing test output survives in the pack
    t14 = load_tasks(only=["t14"])[0]
    pack14 = Path(
        build_handoff("hop", t14, materialize(t14, tmp_path / "w14")).pack_path
    ).read_text()
    assert "HALF-EVEN" in pack14  # the TODO exists only in the working-tree diff
    assert "HALF-EVEN" not in build_handoff("log-tail", t14, tmp_path / "w14").prompt
    t13 = load_tasks(only=["t13"])[0]
    pack13 = Path(
        build_handoff("hop", t13, materialize(t13, tmp_path / "w13")).pack_path
    ).read_text()
    assert "conflicted" in pack13 and "pricing/pricing.py" in pack13


def test_compare_markdown_before_after_with_web_marks():
    base = {
        "runs": [
            _rec("a", "hop", False, cat="hard-noisy", rep=0),
            _rec("a", "hop", False, cat="hard-noisy", rep=1),
            _rec("a", "none", True, cat="hard-noisy"),
        ]
    }
    new = {
        "runs": [
            _rec("a", "hop", True, cat="hard-noisy", rep=0),
            _rec("a", "hop", True, cat="hard-noisy", rep=1),
        ],
        "compare": {"baseline": "old", "condition": "hop", "note": "NOTE-TEXT"},
        "pack_check": {"a": {"fact x": {"old": False, "new": True}}},
    }
    md = report.render_markdown(new, base, web_base={"a.hop.r0"}, web_new=set())
    assert "## Before / after" in md and "NOTE-TEXT" in md
    assert "| a | hard-noisy | 0/2 (0-66%) †1 | 2/2 (34-100%) |" in md
    assert "| a | fact x | no | yes |" in md
    assert "none" not in md.split("## Before / after")[1].split("| task |")[1]  # only the hop rows
    assert "Before / after" not in report.render_markdown(new)  # no baseline given: plain report
