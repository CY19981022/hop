import json
import sys

from test_pack_support import msg

from hop.cli import main
from hop.model import Session, SessionFacts, TestRun
from hop.pack import build_pack, render_markdown


def _suite(repo, code=1):
    (repo / "runtests.py").write_text(
        f"import sys\nprint('=== 1 failed, 4 passed in 0.02s ===')\nsys.exit({code})\n"
    )


def test_build_pack_rerun_replaces_session_run_and_leaves_note(repo):
    _suite(repo)
    s = Session(agent="claude", session_id="s", test_runs=[TestRun("pytest", exit_code=0)])
    pack = build_pack(repo, s, rerun_tests=f"{sys.executable} runtests.py")
    t = pack.last_test_run
    assert t.source == "repo" and t.exit_code == 1 and (t.passed, t.failed) == (4, 1)
    assert any("replaced by the fresh re-run" in w for w in pack.warnings)
    assert any("Make the failing tests pass" in n for n in pack.facts.next_steps)
    assert "source: repo" in render_markdown(pack)


def test_no_rerun_by_default(repo):
    _suite(repo)
    assert build_pack(repo).last_test_run is None


def test_rerun_output_is_redacted(repo):
    (repo / "t.py").write_text("print('DATABASE_PASSWORD=hunter2hunter2')\n")
    pack = build_pack(repo, rerun_tests=f"{sys.executable} t.py")
    assert "hunter2hunter2" not in pack.last_test_run.output_tail
    assert "[REDACTED:secret-assignment]" in pack.last_test_run.output_tail


def test_refiner_via_build_pack_is_optional_and_output_redacted(repo):
    s = Session(agent="claude", session_id="s", messages=[msg("user", "do x")])
    seen = {}

    def refiner(facts: SessionFacts, transcript: str) -> SessionFacts:
        seen["t"] = transcript
        facts.next_steps = ["use key AKIAIOSFODNN7EXAMPLE"]
        return facts

    pack = build_pack(repo, s, refiner=refiner)
    assert "do x" in seen["t"]
    assert all("AKIAIOSFODNN7EXAMPLE" not in n for n in pack.facts.next_steps)
    assert any("refined by a user-supplied refiner" in w for w in pack.warnings)
    assert not any("refined" in w for w in build_pack(repo, s).warnings)


def test_cli_rerun_tests_and_max_tokens(repo, capsys):
    _suite(repo, code=0)
    argv = ["pack", "--no-session", "--cwd", str(repo), "--stdout", "--format", "json"]
    cmd = f"{sys.executable} runtests.py"
    assert main([*argv, "--rerun-tests", cmd, "--max-tokens", "5000"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["last_test_run"]["source"] == "repo" and data["last_test_run"]["passed"] == 4
    assert main([*argv]) == 0
    assert json.loads(capsys.readouterr().out)["last_test_run"] is None


def test_cli_writes_files_and_reports_redaction_note(repo, capsys):
    assert main(["pack", "--no-session", "--cwd", str(repo)]) == 0
    out = capsys.readouterr().out
    assert "wrote" in out and "best-effort" in out


def test_cli_no_redact_warns(repo, capsys):
    assert main(["pack", "--no-session", "--cwd", str(repo), "--no-redact"]) == 0
    assert "redaction is OFF" in capsys.readouterr().err
