"""Module F: launcher argv + `hop resume` target selection. No real agent CLI is ever started."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from f_resume_watch_support import isolated_agent_home, timeout_guard  # noqa: F401

from hop.cli import main
from hop.commands import resume
from hop.launch import (
    bootstrap_prompt,
    build_argv,
    format_command,
    is_installed,
    resolve_argv,
)
from hop.limits import LimitState
from hop.model import LimitEvent

PACK = Path("/repo/.hop/pack-1.md")


def make_bin(tmp_path: Path, names: list[str], body: str = "") -> Path:
    """Fake agent CLIs: record argv + cwd to <bin>/<name>.calls.jsonl, then run ``body``."""
    bindir = tmp_path / "fakebin"
    bindir.mkdir(exist_ok=True)
    for n in names:
        p = bindir / n
        p.write_text(
            f"#!{sys.executable}\n"
            "import json, os, sys\n"
            f"with open({str(bindir / (n + '.calls.jsonl'))!r}, 'a') as f:\n"
            "    f.write(json.dumps({'argv': sys.argv, 'cwd': os.getcwd()}) + '\\n')\n" + body
        )
        p.chmod(0o755)
    return bindir


def calls(bindir: Path, name: str) -> list[dict]:
    f = bindir / f"{name}.calls.jsonl"
    return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []


def fake_path(monkeypatch, bindir: Path) -> None:
    git = shutil.which("git")
    assert git, "git is required for the pack builder"
    monkeypatch.setenv("PATH", os.pathsep.join([str(bindir), str(Path(git).parent)]))


# --------------------------------------------------------------------------- argv


@pytest.mark.parametrize(
    ("agent", "mode", "prefix"),
    [
        ("claude", "interactive", ["claude"]),
        ("claude", "exec", ["claude", "-p"]),
        ("codex", "interactive", ["codex"]),
        ("codex", "exec", ["codex", "exec"]),
        ("gemini", "interactive", ["gemini", "-i"]),
        ("gemini", "exec", ["gemini", "-p"]),
        ("opencode", "interactive", ["opencode", "--prompt"]),
        ("opencode", "exec", ["opencode", "run"]),
    ],
)
def test_build_argv_all_agents_and_modes(agent, mode, prefix):
    argv = build_argv(agent, PACK, Path("/repo"), mode=mode)
    assert argv[:-1] == prefix
    assert argv[-1] == bootstrap_prompt(PACK) and str(PACK) in argv[-1]


def test_build_argv_extra_args_and_errors():
    argv = build_argv("codex", PACK, Path("/r"), mode="exec", extra_args=["--model", "m"])
    assert argv[:4] == ["codex", "exec", "--model", "m"]
    with pytest.raises(KeyError):
        build_argv("cursor", PACK, Path("/r"))
    with pytest.raises(ValueError):
        build_argv("codex", PACK, Path("/r"), mode="batch")


def test_adapter_launch_still_delegates():
    from hop.adapters import get_adapter

    assert get_adapter("gemini").launch(PACK, Path("/r"))[:2] == ["gemini", "-i"]


def test_format_command_posix_and_windows():
    argv = ["claude", "read C:\\a b\\pack.md", 'say "hi"']
    posix = format_command(argv, platform="linux")
    assert posix.startswith("claude 'read C:\\a b\\pack.md'")
    win = format_command(argv, platform="win32")
    assert win == 'claude "read C:\\a b\\pack.md" "say \\"hi\\""'
    assert format_command(["codex", "x"], platform="darwin") == "codex x"


def test_resolve_argv_uses_full_path_windows_shim():
    table = {"claude": r"C:\Users\u\AppData\Roaming\npm\claude.CMD"}
    assert resolve_argv(["claude", "p"], table.get) == [table["claude"], "p"]
    assert resolve_argv(["codex", "p"], table.get) is None
    assert is_installed("claude", table.get) and not is_installed("codex", table.get)


# --------------------------------------------------------------------------- selection

NOW = datetime(2026, 12, 8, 6, 0, tzinfo=timezone.utc)


def _state(tmp_path, **limited_minutes):
    st = LimitState.for_cwd(tmp_path)
    for agent, mins in limited_minutes.items():
        st.mark_limited(
            LimitEvent(agent=agent, message="x"), now=NOW, cooldown=timedelta(minutes=mins)
        )
    return st


def test_auto_skips_source_missing_and_limited(tmp_path):
    installed = {"claude", "codex", "opencode"}
    which = lambda n: f"/bin/{n}" if n in installed else None  # noqa: E731
    st = _state(tmp_path, codex=30)
    ch = resume.choose_target("auto", source="claude", state=st, which=which, now=NOW)
    assert ch.target == "opencode"
    joined = "\n".join(ch.reasons)
    assert (
        "claude: source" in joined
        and "codex: limited" in joined
        and "gemini: not on PATH" in joined
    )
    # after codex's cooldown it is eligible again
    later = NOW + timedelta(minutes=31)
    assert (
        resume.choose_target("auto", source="claude", state=st, which=which, now=later).target
        == "codex"
    )


def test_auto_none_available(tmp_path):
    ch = resume.choose_target("auto", source=None, state=_state(tmp_path), which=lambda n: None)
    assert ch.target is None and len(ch.reasons) == 4


def test_explicit_target_honoured_with_warnings(tmp_path):
    st = _state(tmp_path, codex=30)
    ch = resume.choose_target("codex", source="codex", state=st, which=lambda n: None, now=NOW)
    assert ch.target == "codex" and len(ch.reasons) == 2


def test_preference_order(monkeypatch):
    assert resume.preference("gemini, codex,bogus,codex") == ["gemini", "codex"]
    monkeypatch.setenv("HOP_PREFER", "opencode")
    assert resume.preference() == ["opencode"]
    assert resume.preference("nope") == list(resume.DEFAULT_PREFERENCE)


# --------------------------------------------------------------------------- CLI


def test_resume_auto_launches_first_available_fake_cli(repo, tmp_path, monkeypatch, capsys):
    bindir = make_bin(tmp_path, ["gemini", "opencode"])
    fake_path(monkeypatch, bindir)
    rc = main(["resume", "--no-session", "--to", "auto", "--cwd", str(repo)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "target: gemini" in out
    (call,) = calls(bindir, "gemini")
    assert call["argv"][1] == "-i" and ".hop/pack-" in call["argv"][2]
    assert Path(call["cwd"]).resolve() == repo.resolve()
    assert calls(bindir, "opencode") == []
    st = LimitState.for_cwd(repo)
    assert st.relays and st.relays[-1]["to"] == "gemini"


def test_resume_exec_mode_extra_args_and_prefer(repo, tmp_path, monkeypatch):
    bindir = make_bin(tmp_path, ["codex", "opencode"])
    fake_path(monkeypatch, bindir)
    argv = ["resume", "--no-session", "--to", "auto", "--prefer", "opencode,codex"]
    argv += ["--mode", "exec", "--cwd", str(repo), "--", "--model", "m1"]
    assert main(argv) == 0
    (call,) = calls(bindir, "opencode")
    assert call["argv"][1:4] == ["run", "--model", "m1"]


def test_resume_dry_run_does_not_launch_or_record(repo, tmp_path, monkeypatch, capsys):
    bindir = make_bin(tmp_path, ["codex"])
    fake_path(monkeypatch, bindir)
    assert main(["resume", "--no-session", "--to", "codex", "--dry-run", "--cwd", str(repo)]) == 0
    assert "launch: codex" in capsys.readouterr().out
    assert calls(bindir, "codex") == []
    assert LimitState.for_cwd(repo).relays == []


def test_resume_auto_none_installed(repo, tmp_path, monkeypatch, capsys):
    fake_path(monkeypatch, make_bin(tmp_path, []))
    assert main(["resume", "--no-session", "--to", "auto", "--cwd", str(repo)]) == 1
    assert "no agent available" in capsys.readouterr().err


def test_resume_from_existing_pack_skips_limited_source(repo, tmp_path, monkeypatch, capsys):
    assert main(["pack", "--no-session", "--cwd", str(repo)]) == 0
    js = next((repo / ".hop").glob("pack-*.json"))
    data = json.loads(js.read_text())
    data["source_agent"] = "claude"
    data["limit_event"] = {"agent": "claude", "message": "You've hit your session limit"}
    js.write_text(json.dumps(data))
    bindir = make_bin(tmp_path, ["claude", "codex"])
    fake_path(monkeypatch, bindir)
    capsys.readouterr()
    assert main(["resume", "--pack", str(js), "--to", "auto", "--cwd", str(repo)]) == 0
    (call,) = calls(bindir, "codex")
    assert call["argv"][1].count(str(js.with_suffix(".md"))) == 1
    assert calls(bindir, "claude") == []
    assert LimitState.for_cwd(repo).is_limited("claude")


def test_resume_bad_pack(repo, capsys):
    assert (
        main(["resume", "--pack", str(repo / "nope.json"), "--to", "codex", "--cwd", str(repo)])
        == 1
    )
    assert "cannot read pack" in capsys.readouterr().err


def test_resume_run_with_injected_runner(repo):
    import argparse

    seen = []
    p = argparse.ArgumentParser()
    resume.add_arguments(p)
    args = p.parse_args(["--no-session", "--to", "claude", "--cwd", str(repo)])
    rc = resume.run(
        args,
        which=lambda n: f"/opt/{n}",
        runner=lambda argv, cwd: seen.append((list(argv), cwd)) or 7,
    )
    assert rc == 7
    assert seen[0][0][0] == "/opt/claude" and seen[0][1] == repo.resolve()


# --------------------------------------------------------------------------- E's pack options

PY = sys.executable


def _pack_json(repo: Path) -> dict:
    return json.loads(next((repo / ".hop").glob("pack-*.json")).read_text())


def test_resume_reruns_tests_with_explicit_command(repo, capsys):
    cmd = f"{PY} -c \"print('3 passed in 0.01s')\""
    rc = main(
        [
            "resume",
            "--no-session",
            "--to",
            "codex",
            "--dry-run",
            "--rerun-tests",
            cmd,
            "--cwd",
            str(repo),
        ]
    )
    assert rc == 0
    tr = _pack_json(repo)["last_test_run"]
    assert tr["source"] == "repo" and tr["passed"] == 3


def test_resume_without_rerun_does_not_run_tests(repo):
    marker = repo / "ran.txt"
    cmd = f"{PY} -c \"open({str(marker)!r}, 'w').write('x')\""
    # a command is only executed when --rerun-tests is given
    assert main(["resume", "--no-session", "--to", "codex", "--dry-run", "--cwd", str(repo)]) == 0
    assert not marker.exists()
    assert (
        main(
            [
                "resume",
                "--no-session",
                "--to",
                "codex",
                "--dry-run",
                "--rerun-tests",
                cmd,
                "--cwd",
                str(repo),
            ]
        )
        == 0
    )
    assert marker.exists()


def test_resume_rerun_auto_uses_detected_command(repo, monkeypatch):
    seen = {}
    import hop.pack.builder as builder

    def fake_rerun(cwd, command=None, *, timeout=300.0):
        from hop.model import TestRun

        seen.update(command=command, timeout=timeout)
        return TestRun(command="auto", source="repo", summary="ok")

    monkeypatch.setattr(builder, "rerun_tests", fake_rerun)
    assert (
        main(
            [
                "resume",
                "--no-session",
                "--to",
                "codex",
                "--dry-run",
                "--rerun-tests",
                "--rerun-timeout",
                "12",
                "--cwd",
                str(repo),
            ]
        )
        == 0
    )
    assert seen == {"command": None, "timeout": 12.0}


def test_resume_max_tokens_budget(repo):
    big = "\n".join(f"+line {i} " + "x" * 80 for i in range(600))
    (repo / "a.py").write_text(big + "\n")
    base = ["resume", "--no-session", "--to", "codex", "--dry-run", "--cwd", str(repo)]
    assert main([*base, "--max-tokens", "0"]) == 0
    full = len(next((repo / ".hop").glob("pack-*.md")).read_text())
    for f in (repo / ".hop").glob("pack-*"):
        f.unlink()
    assert main([*base, "--max-tokens", "300"]) == 0
    small = len(next((repo / ".hop").glob("pack-*.md")).read_text())
    assert small < full


def test_pack_options_mapping():
    import argparse

    p = argparse.ArgumentParser()
    resume.add_arguments(p)
    assert resume.pack_options(p.parse_args(["--to", "codex"]))["rerun_tests"] is False
    assert (
        resume.pack_options(p.parse_args(["--to", "codex", "--rerun-tests"]))["rerun_tests"] is True
    )
    o = resume.pack_options(p.parse_args(["--to", "codex", "--rerun-tests", "pytest -q"]))
    assert o["rerun_tests"] == "pytest -q" and o["rerun_timeout"] == 300.0


# --------------------------------------------------------------------------- pack from another project


def _other_repo(tmp_path: Path) -> Path:
    other = tmp_path / "project-b"
    other.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=other, check=True)
    return other


def _pack_of(repo: Path, capsys) -> Path:
    assert main(["pack", "--no-session", "--cwd", str(repo)]) == 0
    capsys.readouterr()
    return next((repo / ".hop").glob("pack-*.json"))


def test_resume_pack_from_other_project_is_refused(repo, tmp_path, monkeypatch, capsys):
    pack = _pack_of(repo, capsys)
    other = _other_repo(tmp_path)
    bindir = make_bin(tmp_path, ["codex"])
    fake_path(monkeypatch, bindir)
    rc = main(["resume", "--pack", str(pack), "--to", "codex", "--cwd", str(other)])
    err_out = capsys.readouterr().err
    assert rc == 1
    assert calls(bindir, "codex") == []
    assert str(repo.resolve()) in err_out and str(other.resolve()) in err_out
    assert "--force" in err_out


def test_resume_pack_from_other_project_with_force_launches_and_warns(
    repo, tmp_path, monkeypatch, capsys
):
    pack = _pack_of(repo, capsys)
    other = _other_repo(tmp_path)
    bindir = make_bin(tmp_path, ["codex"])
    fake_path(monkeypatch, bindir)
    rc = main(["resume", "--pack", str(pack), "--to", "codex", "--force", "--cwd", str(other)])
    err_out = capsys.readouterr().err
    assert rc == 0
    assert len(calls(bindir, "codex")) == 1
    assert "warning" in err_out and "--force" in err_out
    assert str(repo.resolve()) in err_out and str(other.resolve()) in err_out


@pytest.mark.parametrize("subdir", [False, True])
def test_resume_pack_same_project_launches(repo, tmp_path, monkeypatch, capsys, subdir):
    pack = _pack_of(repo, capsys)
    bindir = make_bin(tmp_path, ["codex"])
    fake_path(monkeypatch, bindir)
    cwd = repo
    if subdir:
        cwd = repo / "sub" / "dir"
        cwd.mkdir(parents=True)
    assert main(["resume", "--pack", str(pack), "--to", "codex", "--cwd", str(cwd)]) == 0
    assert len(calls(bindir, "codex")) == 1
    assert "warning" not in capsys.readouterr().err


def test_resume_relative_pack_is_readable_from_target_cwd(repo, monkeypatch, tmp_path, capsys):
    subdir = repo / "src"
    subdir.mkdir()
    pack = _pack_of(repo, capsys)
    monkeypatch.chdir(repo)
    bin_dir = make_bin(
        tmp_path,
        ["codex"],
        """from pathlib import Path
pack = Path(sys.argv[-1].split("Hop handoff pack at ", 1)[1].split(" - it holds", 1)[0])
assert pack.is_absolute() and pack.is_file()
""",
    )
    fake_path(monkeypatch, bin_dir)
    argv = ["resume", "--pack", str(pack.relative_to(repo)), "--to", "codex", "--cwd", str(subdir)]
    assert main(argv) == 0


def test_resume_rejects_a_target_working_in_another_project(repo, tmp_path, monkeypatch, capsys):
    other = _other_repo(tmp_path)
    bindir = make_bin(tmp_path, ["codex"])
    fake_path(monkeypatch, bindir)
    args = ["resume", "--no-session", "--to", "codex", "--cwd", str(repo)]
    assert main([*args, "--", "--cd", str(other)]) == 1
    assert not calls(bindir, "codex") and not (repo / ".hop").exists()
    assert "--force" in capsys.readouterr().err
    assert main([*args, "--force", "--", "--cd", str(other)]) == 0
    assert calls(bindir, "codex") and "warning" in capsys.readouterr().err
