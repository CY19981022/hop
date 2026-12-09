import sys

import pytest
from test_pack_support import call, msg, session_from_claude_fixture

from hop.model import Session, TestRun
from hop.pack.tests_detect import (
    detect_from_messages,
    detect_test_command,
    is_failing,
    is_test_command,
    last_test_run,
    parse_test_output,
    rerun_tests,
)


@pytest.mark.parametrize(
    "cmd",
    [
        "pytest -x -q",
        "python -m pytest tests/",
        "python3.12 -m unittest discover",
        "cd app && npm test",
        "yarn test --watch=false",
        "pnpm run test",
        "uv run pytest -q",
        "FOO=1 cargo test --all",
        "go test ./...",
        "make test",
        ".venv/bin/pytest",
        "npx jest src/",
        "./gradlew test",
        "tox",
    ],
)
def test_recognises_test_commands(cmd):
    assert is_test_command(cmd)


@pytest.mark.parametrize(
    "cmd",
    [
        "pip install pytest",
        "grep -r pytest .",
        "cat tests/test_x.py",
        "ls",
        "echo pytest",
        "git commit -m 'go test'",
    ],
)
def test_ignores_non_test_commands(cmd):
    assert not is_test_command(cmd)


def test_parse_pytest():
    p, f, s = parse_test_output("....F\n=== 1 failed, 14 passed, 2 skipped in 1.20s ===\n")
    assert (p, f) == (14, 1) and s.startswith("1 failed, 14 passed")


def test_parse_pytest_errors_count_as_failed():
    assert parse_test_output("=== 3 passed, 2 errors in 0.5s ===")[:2] == (3, 2)


def test_parse_jest_cargo_unittest_go():
    assert parse_test_output("Tests:       1 failed, 14 passed, 15 total")[:2] == (14, 1)
    cargo = (
        "test result: ok. 3 passed; 0 failed; 0 ignored\ntest result: FAILED. 2 passed; 1 failed;"
    )
    assert parse_test_output(cargo)[:2] == (5, 1)
    ut = "Ran 10 tests in 0.1s\n\nFAILED (failures=2, errors=1)"
    assert parse_test_output(ut)[:2] == (7, 3)
    assert parse_test_output("Ran 4 tests in 0.1s\n\nOK")[:2] == (4, 0)
    go = "ok  \texample.com/a\t0.1s\nFAIL\texample.com/b\t0.2s"
    assert parse_test_output(go)[:2] == (1, 1)
    assert parse_test_output("") == (None, None, "")
    assert parse_test_output("something odd happened")[2] == "something odd happened"


def test_is_failing():
    assert is_failing(TestRun("x", exit_code=1))
    assert is_failing(TestRun("x", failed=2))
    assert not is_failing(TestRun("x", exit_code=0, failed=0))
    assert not is_failing(None)


def test_adapter_test_runs_win_and_are_enriched_without_mutation():
    run = TestRun("pytest", exit_code=1, output_tail="=== 2 failed, 3 passed in 1s ===")
    s = Session(agent="x", session_id="1", test_runs=[TestRun("old"), run])
    got = last_test_run(s)
    assert got.command == "pytest" and (got.passed, got.failed) == (3, 2)
    assert run.passed is None  # adapter's object untouched


def test_detected_from_shell_tool_calls_latest_wins(fixtures):
    s = session_from_claude_fixture(fixtures)
    run = last_test_run(s)
    assert run.command == "pytest -x -q" and run.source == "session"
    assert run.failed == 1 and run.passed == 14
    assert is_failing(run)


def test_detects_codex_argv_and_error_flag():
    c = call("shell", "boom", command=["bash", "-lc", "pytest -q"], is_error=True)
    run = detect_from_messages([msg("assistant", "", tool_calls=[c])])
    assert run.command == "pytest -q" and run.exit_code == 1
    assert (
        detect_from_messages([msg("assistant", "", tool_calls=[call("Read", "x", file_path="a")])])
        is None
    )


def test_no_session_no_run():
    assert last_test_run(None) is None


def test_detect_test_command(tmp_path):
    assert detect_test_command(tmp_path) is None
    (tmp_path / "go.mod").write_text("module x\n")
    assert detect_test_command(tmp_path) == ["go", "test", "./..."]
    (tmp_path / "package.json").write_text('{"scripts": {"test": "jest"}}')
    assert detect_test_command(tmp_path)[:2] == ["npm", "test"]
    (tmp_path / "package.json").write_text("{broken")
    assert detect_test_command(tmp_path) == ["go", "test", "./..."]
    py = tmp_path / "py"
    py.mkdir()
    (py / "pytest.ini").write_text("[pytest]\n")
    assert detect_test_command(py)[1:] == ["-m", "pytest", "-q"]
    mk = tmp_path / "mk"
    mk.mkdir()
    (mk / "Makefile").write_text("test:\n\techo hi\n")
    assert detect_test_command(mk) == ["make", "test"]


def test_rerun_executes_command_and_parses(tmp_path):
    (tmp_path / "t.py").write_text(
        "import sys\nprint('collected')\nprint('=== 1 failed, 2 passed in 0.01s ===')\nsys.exit(1)\n"
    )
    run = rerun_tests(tmp_path, f"{sys.executable} t.py")
    assert run.source == "repo" and run.exit_code == 1
    assert (run.passed, run.failed) == (2, 1)
    assert "collected" in run.output_tail and run.timestamp


def test_rerun_accepts_argv_and_reports_failures_without_raising(tmp_path):
    ok = rerun_tests(tmp_path, [sys.executable, "-c", "print('=== 4 passed in 0.1s ===')"])
    assert ok.exit_code == 0 and ok.passed == 4
    missing = rerun_tests(tmp_path, ["definitely-not-a-real-binary-xyz"])
    assert missing.exit_code is None and "could not start" in missing.summary
    slow = rerun_tests(tmp_path, [sys.executable, "-c", "import time; time.sleep(5)"], timeout=0.3)
    assert "timed out" in slow.summary
    none = rerun_tests(tmp_path)  # nothing detectable in an empty dir
    assert "no test command" in none.summary and none.command == ""
