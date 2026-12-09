"""Benchmark task catalogue: every task is well-formed, self-consistent and contains only invented data."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from bench import session_script  # noqa: E402
from bench.catalog import CATEGORIES, load_tasks  # noqa: E402
from bench.workspace import verify_task  # noqa: E402
from hop.pack import redact_text  # noqa: E402

TASKS = load_tasks()


def test_catalogue_size_and_balance():
    assert 8 <= len(TASKS) <= 20
    assert len({t.id for t in TASKS}) == len(TASKS)
    cats = {t.category for t in TASKS}
    assert cats <= set(CATEGORIES) and cats == set(CATEGORIES)  # both kinds present


def test_load_tasks_filter_by_prefix_and_unknown():
    assert [t.id for t in load_tasks(only=["t01"])] == [TASKS[0].id]
    with pytest.raises(KeyError):
        load_tasks(only=["nope"])


@pytest.mark.parametrize("task", TASKS, ids=lambda t: t.id)
def test_task_layout(task):
    assert task.repo_dir.is_dir() and task.accept_file.is_file() and task.session_file.is_file()
    assert any(task.solution_dir.rglob("*.py"))
    assert task.prompt.strip()
    if task.category != "control":
        assert task.critical_facts, "session-critical tasks must list what only the session knows"
    script = session_script.load_script(task.session_file)
    assert "limit" in script["steps"][-1], "the scripted session must end with a usage limit"
    assert script["steps"][0]["user"] == task.prompt, "first user turn is the original prompt"


@pytest.mark.parametrize("task", TASKS, ids=lambda t: t.id)
def test_cutoff_fails_and_solution_passes(task, tmp_path):
    assert verify_task(task, tmp_path) == {
        "cutoff_fails": True,
        "solution_passes": True,
        "solution_visible_tests_pass": True,
    }


@pytest.mark.parametrize("task", TASKS, ids=lambda t: t.id)
def test_session_normalised_model(task):
    s = session_script.to_session(session_script.load_script(task.session_file), "/w")
    assert s.limit_events and s.limit_events[-1].window == "five_hour"
    assert s.messages[0].role == "user" and s.messages[0].text == task.prompt
    assert s.files_touched or task.category in ("git-state", "hard-hidden-state")
    assert all(not t.is_error or t.exit_code for m in s.messages for t in m.tool_calls)


@pytest.mark.parametrize("task", TASKS, ids=lambda t: t.id)
def test_claude_native_records(task, tmp_path):
    script = session_script.load_script(task.session_file)
    recs = session_script.to_claude_records(script, "/home/dev/p")
    uuids = [r["uuid"] for r in recs]
    assert len(set(uuids)) == len(uuids) and recs[0]["parentUuid"] is None
    assert [r["parentUuid"] for r in recs[1:]] == uuids[:-1]  # a single chain: no branches
    last = recs[-1]
    assert last["error"] == "rate_limit" and last["message"]["model"] == "<synthetic>"
    path = session_script.write_claude_session(script, "/home/dev/p", tmp_path)
    assert path.parent.name == "-home-dev-p"
    assert [json.loads(line) for line in path.read_text().splitlines()] == recs


def test_fixtures_contain_no_secret_shapes():
    """Fixtures must be invented: nothing in bench/tasks may trip the Hop redactor's token shapes.

    ``secret-assignment`` is only checked for non-Python files: it false-positives on code such as
    ``self.tokens = ...`` (task t05), which is itself a finding reported in bench/README.md.
    """
    for f in (ROOT / "bench" / "tasks").rglob("*"):
        if (
            f.is_file()
            and f.suffix != ".pyc"
            and not any(
                part.startswith(".") or part == "__pycache__" for part in f.relative_to(ROOT).parts
            )
        ):
            _, report = redact_text(f.read_text(encoding="utf-8"))
            kinds = set(report.kinds) - ({"secret-assignment"} if f.suffix == ".py" else set())
            assert not kinds, f"{f} looks like it contains a secret: {report.kinds}"
