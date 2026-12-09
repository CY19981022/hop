"""Module F: `hop watch -- <agent>` wrapper mode, end-to-end with fake CLI scripts.

The fake CLIs live in a temp dir that is the only agent dir on PATH; no real agent is started,
HOME points at a temp dir.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from f_resume_watch_support import isolated_agent_home, timeout_guard  # noqa: F401

from hop.cli import main
from hop.commands import watch
from hop.limits import LimitState
from hop.model import Message, Session

LIMIT = {
    "claude": "You've hit your session limit · resets 5:20pm (Asia/Shanghai)",
    "codex": "You\u2019ve hit your usage limit. Try again at 3:42 PM.",
    "gemini": "[API Error: RESOURCE_EXHAUSTED] You have exhausted your daily quota on this model.",
    "opencode": "AI_APICallError: Rate limit exceeded",
}


def make_agent(bindir: Path, name: str, *, limit: bool, hang: float = 0.0, rc: int = 0) -> None:
    """A fake agent CLI: logs its argv, prints some work, optionally a limit error, then hangs."""
    bindir.mkdir(exist_ok=True)
    msg = LIMIT[name] if limit else "all done"
    p = bindir / name
    p.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys, time\n"
        f"with open({str(bindir / (name + '.calls.jsonl'))!r}, 'a') as f:\n"
        "    f.write(json.dumps({'argv': sys.argv, 'cwd': os.getcwd()}) + '\\n')\n"
        "print('\\x1b[32mworking on todo/parser.py\\x1b[0m', flush=True)\n"
        f"print({msg!r}, flush=True)\n"
        f"time.sleep({hang})\n"
        f"sys.exit({rc})\n"
    )
    p.chmod(0o755)


def calls(bindir: Path, name: str) -> list[dict]:
    f = bindir / f"{name}.calls.jsonl"
    return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []


@pytest.fixture
def bindir(tmp_path, monkeypatch) -> Path:
    d = tmp_path / "fakebin"
    d.mkdir()
    git = shutil.which("git")
    assert git
    monkeypatch.setenv("PATH", os.pathsep.join([str(d), str(Path(git).parent)]))
    return d


def test_no_limit_passes_exit_code_through(repo, bindir, capsys):
    make_agent(bindir, "claude", limit=False, rc=5)
    assert main(["watch", "--once", "--cwd", str(repo), "--", "claude", "-p", "hi"]) == 5
    assert "all done" in capsys.readouterr().out
    assert calls(bindir, "claude")[0]["argv"][1:] == ["-p", "hi"]
    assert not (repo / ".hop" / "limits.json").exists()


def test_limit_kills_child_packs_and_switches(repo, bindir, capsys):
    make_agent(bindir, "claude", limit=True, hang=60)
    make_agent(bindir, "codex", limit=False)
    t0 = time.monotonic()
    rc = main(
        [
            "watch",
            "--once",
            "--cwd",
            str(repo),
            "--on-limit",
            "switch",
            "--kill-grace",
            "1",
            "--",
            "claude",
        ]
    )
    assert time.monotonic() - t0 < 20, "the limited child must be stopped, not waited for"
    assert rc == 0
    cap = capsys.readouterr()
    assert "claude hit a usage limit" in cap.err and "pack:" in cap.err
    (call,) = calls(bindir, "codex")
    prompt = call["argv"][1]
    pack_md = Path(prompt.split("Hop handoff pack at ")[1].split(" - ")[0])
    assert pack_md.exists() and pack_md.parent == repo.resolve() / ".hop"
    pack = json.loads(pack_md.with_suffix(".json").read_text())
    assert pack["source_agent"] == "claude" and pack["target_agent"] == "codex"
    assert "session limit" in pack["limit_event"]["message"]
    assert Path(call["cwd"]).resolve() == repo.resolve()
    st = LimitState.for_cwd(repo)
    assert st.is_limited("claude") and st.relays[-1] == {
        **st.relays[-1],
        "from": "claude",
        "to": "codex",
    }


def test_chain_until_max_hops(repo, bindir, capsys):
    for name in ("claude", "codex", "gemini", "opencode"):
        make_agent(bindir, name, limit=True)
    rc = main(
        [
            "watch",
            "--cwd",
            str(repo),
            "--on-limit",
            "switch",
            "--max-hops",
            "2",
            "--",
            "claude",
        ]
    )
    assert rc == 0
    assert len(calls(bindir, "codex")) == 1 and len(calls(bindir, "gemini")) == 1
    assert calls(bindir, "opencode") == []
    err = capsys.readouterr().err
    assert "--max-hops 2 reached" in err
    st = LimitState.for_cwd(repo)
    assert {"claude", "codex", "gemini"} <= set(st.limited)


def test_no_ping_pong_when_everyone_is_limited(repo, bindir, capsys):
    make_agent(bindir, "claude", limit=True)
    make_agent(bindir, "codex", limit=True)
    rc = main(
        [
            "watch",
            "--cwd",
            str(repo),
            "--on-limit",
            "switch",
            "--prefer",
            "claude,codex",
            "--",
            "claude",
        ]
    )
    assert rc == 0
    assert len(calls(bindir, "claude")) == 1 and len(calls(bindir, "codex")) == 1
    assert "no fallback agent available" in capsys.readouterr().err


def test_limited_agent_stays_skipped_across_runs(repo, bindir):
    make_agent(bindir, "claude", limit=True)
    make_agent(bindir, "codex", limit=False)
    make_agent(bindir, "gemini", limit=False)
    assert (
        main(["watch", "--once", "--cwd", str(repo), "--on-limit", "switch", "--", "claude"]) == 0
    )
    # second run starting from gemini: claude is still in cooldown, codex is next
    make_agent(bindir, "gemini", limit=True)
    assert (
        main(["watch", "--once", "--cwd", str(repo), "--on-limit", "switch", "--", "gemini"]) == 0
    )
    assert len(calls(bindir, "claude")) == 1  # never relaunched as a target
    assert len(calls(bindir, "codex")) == 2


def test_prompt_mode_without_terminal_only_packs(repo, bindir, capsys):
    make_agent(bindir, "gemini", limit=True)
    make_agent(bindir, "opencode", limit=False)
    assert main(["watch", "--cwd", str(repo), "--", "gemini"]) == 0  # default --on-limit prompt
    assert calls(bindir, "opencode") == []
    err = capsys.readouterr().err
    assert "next: opencode --prompt" in err
    assert list((repo / ".hop").glob("pack-*.md"))


def test_prompt_mode_confirmed_via_injection(repo, bindir):
    import argparse

    make_agent(bindir, "opencode", limit=True)
    make_agent(bindir, "claude", limit=False)
    p = argparse.ArgumentParser()
    watch.add_arguments(p)
    args = p.parse_args(["--once", "--cwd", str(repo), "--", "opencode"])
    asked = []
    rc = watch.run(args, confirm=lambda q: asked.append(q) or True)
    assert rc == 0 and asked == ["Switch to claude now?"]
    assert len(calls(bindir, "claude")) == 1


def test_pack_only_mode_and_explicit_target(repo, bindir, capsys):
    make_agent(bindir, "codex", limit=True)
    make_agent(bindir, "gemini", limit=False)
    rc = main(
        [
            "watch",
            "--cwd",
            str(repo),
            "--on-limit",
            "pack",
            "--to",
            "gemini",
            "--mode",
            "exec",
            "--target-arg=--model",
            "--target-arg",
            "flash",
            "--",
            "codex",
        ]
    )
    assert rc == 0
    assert calls(bindir, "gemini") == []
    err = capsys.readouterr().err
    assert "next: gemini -p --model flash" in err
    assert "parser.py" not in err.split("usage limit")[1].splitlines()[0]  # only the limit line


def test_unknown_wrapped_command_uses_all_patterns(repo, bindir, tmp_path):
    script = bindir / "my-agent-wrapper"
    script.write_text(f"#!{sys.executable}\nprint({LIMIT['gemini']!r})\n")
    script.chmod(0o755)
    make_agent(bindir, "claude", limit=False)
    assert (
        main(
            [
                "watch",
                "--once",
                "--cwd",
                str(repo),
                "--on-limit",
                "switch",
                "--",
                "my-agent-wrapper",
            ]
        )
        == 0
    )
    assert len(calls(bindir, "claude")) == 1
    assert LimitState.for_cwd(repo).is_limited("gemini")


def test_missing_command(repo, bindir, capsys):
    assert main(["watch", "--once", "--cwd", str(repo), "--", "claude"]) == 1
    assert "not found on PATH" in capsys.readouterr().err


def test_needs_agent_or_command(repo, capsys):
    assert main(["watch", "--once", "--cwd", str(repo)]) == 1
    assert "--agent" in capsys.readouterr().err


def test_agent_from_command():
    assert watch.agent_from_command(["/usr/bin/claude", "-p"]) == "claude"
    assert watch.agent_from_command([r"C:\npm\codex.CMD"]) == "codex"
    assert watch.agent_from_command(["gemini.exe"]) == "gemini"
    assert watch.agent_from_command(["npx"]) is None and watch.agent_from_command([]) is None


def test_bootstrap_echo_is_not_a_limit(repo, bindir):
    """The next TUI echoes the bootstrap prompt; that must not trigger a second hop."""
    make_agent(bindir, "claude", limit=True)
    echo = bindir / "opencode"
    echo.write_text(
        f"#!{sys.executable}\nimport sys, json\n"
        f"open({str(bindir / 'opencode.calls.jsonl')!r}, 'a').write(json.dumps({{'argv': sys.argv}}) + '\\n')\n"
        "print(sys.argv[-1])\n"
    )
    echo.chmod(0o755)
    rc = main(
        [
            "watch",
            "--once",
            "--cwd",
            str(repo),
            "--on-limit",
            "switch",
            "--prefer",
            "opencode",
            "--",
            "claude",
        ]
    )
    assert rc == 0 and len(calls(bindir, "opencode")) == 1
    assert not LimitState.for_cwd(repo).is_limited("opencode")


@pytest.mark.skipif(os.name != "posix", reason="pty is POSIX only")
def test_run_child_through_pty(tmp_path):
    import io

    script = tmp_path / "tui"
    script.write_text(
        f"#!{sys.executable}\nimport sys, time\n"
        "print('tty' if sys.stdout.isatty() else 'pipe', flush=True)\n"
        f"print({LIMIT['codex']!r}, flush=True)\ntime.sleep(30)\n"
    )
    script.chmod(0o755)
    out = io.StringIO()
    t0 = time.monotonic()
    res = watch.run_child([str(script)], tmp_path, "codex", out=out, use_pty=True, kill_grace=1)
    assert time.monotonic() - t0 < 15
    assert res.event is not None and res.event.agent == "codex"
    assert "tty" in res.tail


def test_session_for_pack_prefers_adapter_session(tmp_path):
    from hop.model import LimitEvent, Session

    ev = LimitEvent(agent="claude", message="limit")
    real = Session(agent="claude", session_id="abc")
    s = watch.session_for_pack("claude", tmp_path, ev, "tail", loader=lambda a, c: real)
    assert s is real and s.limit_events == [ev]
    s2 = watch.session_for_pack("claude", tmp_path, ev, "l1\n\nl2", loader=lambda a, c: None)
    assert s2.session_id.startswith("hop-watch-") and s2.messages[0].text == "l1\nl2"
    assert s2.limit_events == [ev] and s2.warnings


def test_watch_passes_pack_options_to_builder(repo, bindir, monkeypatch):
    make_agent(bindir, "claude", limit=True)
    make_agent(bindir, "codex", limit=False)
    seen = {}
    import hop.commands.resume as resume_mod

    real = resume_mod.build_pack

    def spy(cwd, session=None, **kw):
        seen.update(kw)
        return real(cwd, session, **kw)

    monkeypatch.setattr(resume_mod, "build_pack", spy)
    rc = main(
        [
            "watch",
            "--cwd",
            str(repo),
            "--on-limit",
            "pack",
            "--max-tokens",
            "500",
            "--rerun-timeout",
            "9",
            "--",
            "claude",
        ]
    )
    assert rc == 0
    assert seen["max_tokens"] == 500 and seen["rerun_timeout"] == 9.0
    assert seen["rerun_tests"] is False


@pytest.mark.parametrize("force", [False, True])
def test_wrapper_checks_loaded_session_project(repo, bindir, monkeypatch, capsys, force):
    from hop.model import Session

    other = repo.parent / (repo.name + "-other")
    other.mkdir()
    make_agent(bindir, "claude", limit=True)
    make_agent(bindir, "codex", limit=False)
    session = Session(agent="claude", session_id="different-project", cwd=str(other))
    monkeypatch.setattr(watch, "_load_session", lambda agent, cwd: session)
    args = ["watch", "--cwd", str(repo), "--to", "codex", "--on-limit", "switch"]
    if force:
        args.append("--force")
    assert main([*args, "--", "claude"]) == (0 if force else 1)
    assert bool(calls(bindir, "codex")) == force
    assert bool(list((repo / ".hop").glob("pack-*.json"))) == force
    assert ("warning" if force else "No pack written") in capsys.readouterr().err


@pytest.mark.parametrize("override", ["--cd", "-C", "--cd="])
def test_wrapper_rejects_a_codex_project_override_before_starting(repo, bindir, capsys, override):
    other = repo.parent / (repo.name + "-other")
    other.mkdir()
    make_agent(bindir, "codex", limit=True)
    make_agent(bindir, "claude", limit=False)
    flags = [f"{override}{other}"] if override.endswith("=") else [override, str(other)]
    rc = main(
        [
            "watch",
            "--cwd",
            str(repo),
            "--to",
            "claude",
            "--on-limit",
            "switch",
            "--",
            "codex",
            *flags,
        ]
    )
    assert rc == 1
    assert not calls(bindir, "codex") and not calls(bindir, "claude")
    assert not (repo / ".hop").exists()
    assert "--force" in capsys.readouterr().err


def test_wrapper_chain_inherits_pack_without_a_second_adapter_log(repo, bindir, monkeypatch):
    from hop.model import Message, Session

    session = Session(
        agent="claude",
        session_id="initial",
        cwd=str(repo),
        # written while the wrapped child runs, i.e. after the child started
        updated_at=(watch.datetime.now(watch.timezone.utc) + timedelta(minutes=5)).isoformat(),
        messages=[Message("user", "Keep the original task through the relay")],
    )
    monkeypatch.setattr(
        watch, "_load_session", lambda agent, cwd: session if agent == "claude" else None
    )
    make_agent(bindir, "claude", limit=True)
    make_agent(bindir, "codex", limit=True)
    make_agent(bindir, "gemini", limit=False)
    assert (
        main(
            [
                "watch",
                "--cwd",
                str(repo),
                "--prefer",
                "codex,gemini",
                "--on-limit",
                "switch",
                "--",
                "claude",
            ]
        )
        == 0
    )
    (received,) = calls(bindir, "gemini")
    prompt = received["argv"][-1]
    md = Path(prompt.split("Hop handoff pack at ", 1)[1].split(" - it holds", 1)[0])
    pack = json.loads(md.with_suffix(".json").read_text())
    assert pack["facts"]["goal"] == "Keep the original task through the relay"
    assert Path(pack["parent_pack"]).is_file()


def test_wrapper_rejects_a_fallback_to_another_project(repo, bindir, capsys):
    outside = repo.parent / (repo.name + "-outside")
    outside.mkdir()
    make_agent(bindir, "claude", limit=True)
    make_agent(bindir, "codex", limit=False)
    rc = main(
        [
            "watch",
            "--cwd",
            str(repo),
            "--to",
            "codex",
            "--on-limit",
            "switch",
            f"--target-arg=--cd={outside}",
            "--",
            "claude",
        ]
    )
    assert rc == 1
    assert calls(bindir, "claude") and not calls(bindir, "codex")
    assert not list((repo / ".hop").glob("pack-*.json"))
    assert LimitState.for_cwd(repo).relays == []
    assert "--force" in capsys.readouterr().err


def test_declared_wrapper_agent_enables_its_working_directory_check(repo, bindir):
    other = repo.parent / (repo.name + "-outside")
    other.mkdir()
    make_agent(bindir, "codex", limit=True)
    (bindir / "codex").rename(bindir / "codex-wrapper")
    make_agent(bindir, "claude", limit=False)
    opts = [
        "watch",
        "--agent",
        "codex",
        "--cwd",
        str(repo),
        "--to",
        "claude",
        "--on-limit",
        "switch",
    ]
    assert main([*opts, "--", "codex-wrapper", "--cd", str(other)]) == 1
    assert not calls(bindir, "codex") and not calls(bindir, "claude")


def test_pack_only_still_packs_when_the_unused_fallback_selects_another_directory(repo, bindir):
    other = repo.parent / (repo.name + "-outside")
    other.mkdir()
    make_agent(bindir, "claude", limit=True)
    make_agent(bindir, "codex", limit=False)
    args = [
        "watch",
        "--cwd",
        str(repo),
        "--on-limit",
        "pack",
        "--to",
        "codex",
        f"--target-arg=--cd={other}",
        "--",
        "claude",
    ]
    assert main(args) == 0
    assert len(list((repo / ".hop").glob("pack-*.json"))) == 1
    assert not calls(bindir, "codex")


# --------------------------------------------------------- stale / unrelated stored sessions


def _iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _stored_session(cwd: Path, updated: datetime, goal: str) -> Session:
    return Session(
        agent="claude",
        session_id="stored-" + goal.replace(" ", "-"),
        cwd=str(cwd),
        updated_at=_iso_utc(updated),
        messages=[Message("user", goal)],
    )


def _packed(repo: Path) -> dict:
    (path,) = (repo / ".hop").glob("pack-*.json")
    return json.loads(path.read_text())


def test_wrapper_drops_a_stale_session_of_another_project_instead_of_failing(
    repo, bindir, monkeypatch, capsys
):
    other = repo.parent / (repo.name + "-other")
    other.mkdir()
    make_agent(bindir, "claude", limit=True)
    make_agent(bindir, "codex", limit=False)
    stale = _stored_session(
        other, datetime.now(timezone.utc) - timedelta(hours=2), "Old task in another project"
    )
    monkeypatch.setattr(watch, "_load_session", lambda agent, cwd: stale)
    rc = main(
        ["watch", "--cwd", str(repo), "--to", "codex", "--on-limit", "switch", "--", "claude"]
    )
    assert rc == 0
    assert calls(bindir, "codex")
    pack = _packed(repo)
    assert "Old task in another project" not in json.dumps(pack)
    assert any("reconstructed by" in w for w in pack["warnings"])
    assert "No pack written" not in capsys.readouterr().err


def test_wrapper_drops_an_unrelated_newer_session_of_another_project(repo, bindir, monkeypatch):
    """Second hop: the relayed agent was started by Hop, but the adapter's newest session is an
    unrelated one from another project. It must be dropped, not rejected by the project check."""
    other = repo.parent / (repo.name + "-other")
    other.mkdir()
    make_agent(bindir, "claude", limit=True)
    make_agent(bindir, "codex", limit=True)
    make_agent(bindir, "gemini", limit=False)
    initial = _stored_session(
        repo, datetime.now(timezone.utc) + timedelta(minutes=5), "Keep the original task"
    )
    unrelated = _stored_session(
        other, datetime.now(timezone.utc) + timedelta(hours=1), "Unrelated task elsewhere"
    )

    def loader(agent, cwd):
        return {"claude": initial, "codex": unrelated}.get(agent)

    monkeypatch.setattr(watch, "_load_session", loader)
    rc = main(
        [
            "watch",
            "--cwd",
            str(repo),
            "--prefer",
            "codex,gemini",
            "--on-limit",
            "switch",
            "--",
            "claude",
        ]
    )
    assert rc == 0
    (received,) = calls(bindir, "gemini")
    prompt = received["argv"][-1]
    md = Path(prompt.split("Hop handoff pack at ", 1)[1].split(" - it holds", 1)[0])
    pack = json.loads(md.with_suffix(".json").read_text())
    assert pack["facts"]["goal"] == "Keep the original task"
    assert Path(pack["parent_pack"]).is_file()
    for path in (repo / ".hop").glob("pack-*.json"):
        assert "Unrelated task elsewhere" not in path.read_text()


def test_wrapper_still_refuses_a_current_session_of_another_project(repo, bindir, monkeypatch):
    other = repo.parent / (repo.name + "-other")
    other.mkdir()
    make_agent(bindir, "claude", limit=True)
    make_agent(bindir, "codex", limit=False)
    current = _stored_session(
        other, datetime.now(timezone.utc) + timedelta(minutes=5), "Current task elsewhere"
    )
    monkeypatch.setattr(watch, "_load_session", lambda agent, cwd: current)
    rc = main(
        ["watch", "--cwd", str(repo), "--to", "codex", "--on-limit", "switch", "--", "claude"]
    )
    assert rc == 1
    assert not calls(bindir, "codex")
    assert not list((repo / ".hop").glob("pack-*.json"))


class _FixedClock(datetime):
    fixed = datetime(2026, 12, 9, 7, 0, 0, 800000, tzinfo=timezone.utc)

    @classmethod
    def now(cls, tz=None):
        return cls.fixed if tz is None else cls.fixed.astimezone(tz)


@pytest.mark.parametrize(
    ("updated_at", "used"),
    [
        ("2026-12-09T07:00:00.200Z", False),  # same second, 600 ms before the child started
        ("2026-12-09T15:00:00.200+08:00", False),  # same instant, written with another offset
        ("2026-12-09T07:00:00.900Z", True),  # same second, after the child started
        ("2026-12-09T07:00:00Z", True),  # whole-second stamp: could be anywhere in that second
        ("2026-12-09T06:59:59Z", False),  # whole-second stamp of an earlier second
    ],
)
def test_wrapper_compares_session_age_with_subsecond_precision(
    repo, bindir, monkeypatch, updated_at, used
):
    make_agent(bindir, "claude", limit=True)
    make_agent(bindir, "codex", limit=False)
    stored = Session(
        agent="claude",
        session_id="stored",
        cwd=str(repo),
        updated_at=updated_at,
        messages=[Message("user", "Goal from the stored session")],
    )
    monkeypatch.setattr(watch, "datetime", _FixedClock)
    monkeypatch.setattr(watch, "_load_session", lambda agent, cwd: stored)
    rc = main(
        ["watch", "--cwd", str(repo), "--to", "codex", "--on-limit", "switch", "--", "claude"]
    )
    assert rc == 0
    pack = _packed(repo)
    assert ("Goal from the stored session" in json.dumps(pack)) is used
