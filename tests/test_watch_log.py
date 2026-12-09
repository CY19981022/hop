"""Module F: `hop watch --agent A` log mode (raw --log file and adapter-backed). Fake data only."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from f_resume_watch_support import isolated_agent_home, timeout_guard  # noqa: F401

from hop.cli import main
from hop.commands import watch
from hop.limits import LimitState
from hop.model import LimitEvent, Message, Session, SessionRef

CLAUDE_LIMIT = {
    "type": "assistant",
    "timestamp": "2026-12-08T05:00:00Z",
    "isApiErrorMessage": True,
    "apiError": "usage_limit_reached",
    "quotaLimits": {"status": "rejected", "resetsAt": 4102444800, "rateLimitType": "five_hour"},
    "message": {
        "model": "<synthetic>",
        "content": [{"type": "text", "text": "You've hit your session limit"}],
    },
}
NORMAL = {
    "type": "assistant",
    "message": {"content": [{"type": "text", "text": "Edited parser.py"}]},
}


def parse(*argv: str) -> argparse.Namespace:
    p = argparse.ArgumentParser()
    watch.add_arguments(p)
    return p.parse_args(list(argv))


def which_all(name: str) -> str:
    return f"/fake/{name}"


def test_once_on_log_file(repo, tmp_path, capsys):
    log = tmp_path / "s.jsonl"
    log.write_text(json.dumps(NORMAL) + "\n")
    assert (
        main(["watch", "--agent", "claude", "--log", str(log), "--once", "--cwd", str(repo)]) == 0
    )
    assert "no usage limit" in capsys.readouterr().out
    log.write_text(json.dumps(NORMAL) + "\n" + json.dumps(CLAUDE_LIMIT) + "\n")
    rc = main(
        [
            "watch",
            "--agent",
            "claude",
            "--log",
            str(log),
            "--once",
            "--on-limit",
            "pack",
            "--cwd",
            str(repo),
        ]
    )
    assert rc == 1  # limit found; pack written, nothing launched
    st = LimitState.for_cwd(repo)
    assert st.limited["claude"]["until"].startswith("2100-01-01")
    assert st.limited["claude"]["window"] == "five_hour"
    assert list((repo / ".hop").glob("pack-*.md"))


def test_once_ignores_expired_limit(repo, tmp_path):
    old = {**CLAUDE_LIMIT, "quotaLimits": {"status": "rejected", "resetsAt": 1000000000}}
    log = tmp_path / "s.jsonl"
    log.write_text(json.dumps(old) + "\n")
    assert (
        main(["watch", "--agent", "claude", "--log", str(log), "--once", "--cwd", str(repo)]) == 0
    )


def test_once_missing_log(repo, tmp_path, capsys):
    rc = main(
        ["watch", "--agent", "codex", "--log", str(tmp_path / "x"), "--once", "--cwd", str(repo)]
    )
    assert rc == 1 and "does not exist" in capsys.readouterr().err


def test_tail_detects_only_new_records_and_launches(repo, tmp_path):
    log = tmp_path / "rollout.jsonl"
    old_limit = {
        "type": "event_msg",
        "payload": {
            "type": "error",
            "codex_error_info": "usage_limit_exceeded",
            "message": "You’ve hit your usage limit. Try again later.",
        },
    }
    log.write_text(json.dumps(old_limit) + "\n")  # history before watch started: ignored
    polls = []

    def sleep(_s: float) -> None:
        # No --once here on purpose: this tests *continuous* tailing (history ignored, new limit
        # detected). The guard keeps the loop finite even if detection breaks.
        polls.append(1)
        if len(polls) > 5:
            raise AssertionError("watch kept polling: new limit in the log was not detected")
        with log.open("a") as f:
            if len(polls) == 1:
                f.write(
                    json.dumps({"type": "event_msg", "payload": {"type": "agent_message"}}) + "\n"
                )
                f.write('{"type": "event_msg", "payl')  # partial line, completed next poll
            else:
                f.write(
                    'oad": {"type": "error", "codex_error_info": "usage_limit_exceeded", '
                    '"message": "You’ve hit your usage limit."}}\n'
                )

    launched = []
    args = parse(
        "--agent",
        "codex",
        "--log",
        str(log),
        "--on-limit",
        "switch",
        "--interval",
        "0",
        "--prefer",
        "gemini",
        "--cwd",
        str(repo),
    )
    rc = watch.run(args, which=which_all, runner=lambda a, c: launched.append(a) or 0, sleep=sleep)
    assert rc == 0 and len(polls) == 2
    (argv,) = launched
    assert argv[:2] == ["/fake/gemini", "-i"]
    assert LimitState.for_cwd(repo).is_limited("codex")


def bounded_sleep(limit: int = 5):
    """sleep stub for continuous-mode tests: aborts after ``limit`` polls instead of hanging."""
    polls: list[int] = []

    def sleep(_s: float) -> None:
        polls.append(1)
        if len(polls) > limit:
            raise AssertionError("watch kept polling: expected limit event was not detected")

    return sleep


class FakeAdapter:
    name = "claude"
    display_name = "Fake Claude"
    implemented = True

    def __init__(self, sessions: list[Session]):
        self.sessions = sessions  # successive load() results

    def list_sessions(self, cwd=None):
        return [SessionRef(agent="claude", session_id="s1")]

    def load(self, sid):
        return self.sessions.pop(0) if len(self.sessions) > 1 else self.sessions[0]


def _sess(*events: LimitEvent, messages=(), cwd: str | None = None) -> Session:
    return Session(
        agent="claude",
        session_id="s1",
        cwd=cwd,
        limit_events=list(events),
        messages=list(messages),
    )


def test_adapter_mode_new_event_triggers(repo, monkeypatch):
    ev_old = LimitEvent(agent="claude", message="old limit", timestamp="2026-12-07T00:00:00Z")
    ev_new = LimitEvent(agent="claude", message="You've hit your weekly limit", window="seven_day")
    fake = FakeAdapter([_sess(ev_old), _sess(ev_old), _sess(ev_old, ev_new)])
    monkeypatch.setattr(watch, "get_adapter", lambda name, root=None: fake)
    launched = []
    args = parse(
        "--agent",
        "claude",
        "--on-limit",
        "switch",
        "--to",
        "opencode",
        "--interval",
        "0",
        "--cwd",
        str(repo),
    )
    rc = watch.run(
        args, which=which_all, runner=lambda a, c: launched.append(a) or 3, sleep=bounded_sleep()
    )
    assert rc == 3 and launched[0][:2] == ["/fake/opencode", "--prompt"]
    pack = json.loads(next((repo / ".hop").glob("pack-*.json")).read_text())
    assert pack["limit_event"]["window"] == "seven_day"


def test_adapter_mode_once_recovered_vs_active(repo, monkeypatch):
    ev = LimitEvent(agent="claude", message="limit", timestamp="2026-12-08T01:00:00Z")
    later = Message(role="assistant", text="back again", timestamp="2026-12-08T02:00:00Z")
    monkeypatch.setattr(
        watch, "get_adapter", lambda n, root=None: FakeAdapter([_sess(ev, messages=[later])])
    )
    args = parse("--agent", "claude", "--once", "--on-limit", "pack", "--cwd", str(repo))
    assert watch.run(args, which=which_all) == 0  # recovered: next normal assistant line
    monkeypatch.setattr(watch, "get_adapter", lambda n, root=None: FakeAdapter([_sess(ev)]))
    assert watch.run(args, which=which_all) == 1


def test_adapter_mode_text_fallback_from_error_messages(repo, monkeypatch):
    msg = Message(
        role="assistant", kind="error", text="RESOURCE_EXHAUSTED", timestamp="2026-12-08T01:00:00Z"
    )
    sess = Session(agent="gemini", session_id="g", messages=[msg])
    fake = FakeAdapter([sess])
    fake.name = "gemini"
    monkeypatch.setattr(watch, "get_adapter", lambda n, root=None: fake)
    args = parse("--agent", "gemini", "--once", "--on-limit", "pack", "--cwd", str(repo))
    assert watch.run(args, which=which_all) == 1
    assert LimitState.for_cwd(repo).is_limited("gemini")


def test_adapter_not_implemented_is_clear(repo, monkeypatch, capsys):
    class Stub:
        name = "codex"
        display_name = "Codex CLI"
        implemented = False

        def list_sessions(self, cwd=None):
            raise NotImplementedError("codex adapter: list_sessions")

    monkeypatch.setattr(watch, "get_adapter", lambda name, root=None: Stub())
    # --once: even if a future change made this poll, it would check once and return
    assert main(["watch", "--agent", "codex", "--once", "--cwd", str(repo)]) == 2
    assert "not implemented" in capsys.readouterr().err


def test_cooldown_used_when_reset_unknown(repo, tmp_path):
    log = tmp_path / "g.jsonl"
    log.write_text(json.dumps({"id": "m1", "type": "error", "content": "Quota exceeded"}) + "\n")
    args = parse(
        "--agent",
        "gemini",
        "--log",
        str(log),
        "--once",
        "--on-limit",
        "pack",
        "--cooldown",
        "120",
        "--cwd",
        str(repo),
    )
    assert watch.run(args, which=which_all) == 1
    st = LimitState.for_cwd(repo)
    now = datetime.now(timezone.utc)
    assert st.is_limited("gemini", now=now + timedelta(seconds=60))
    assert not st.is_limited("gemini", now=now + timedelta(seconds=180))


def test_rejects_negative_limits(repo, capsys):
    assert (
        main(["watch", "--once", "--agent", "claude", "--max-hops", "-1", "--cwd", str(repo)]) == 1
    )


def test_read_new_handles_truncation(tmp_path):
    f = tmp_path / "x.log"
    f.write_text("a\nb\n")
    text, off = watch._read_new(f, 0)
    assert text == "a\nb\n" and off == 4
    f.write_text("c\n")  # rotated / truncated
    assert watch._read_new(f, off) == ("c\n", 2)
    assert watch._read_new(Path(tmp_path / "missing"), 3) == ("", 3)


def test_once_help_describes_exit_codes(capsys):
    with pytest.raises(SystemExit) as e:
        main(["watch", "--help"])
    assert e.value.code == 0
    text = " ".join(capsys.readouterr().out.split())
    once = text.split("--once", 2)[-1].split("--interval")[0]
    assert "log mode" in once and "0 = no limit" in once
    assert "1 = limit found but no relay" in once
    assert "target's exit code" in once
    assert "wrapper mode" in once and "never exits early" in once


# --------------------------------------------------------------------------- session log from another project


def _git_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=path, check=True)
    return path


def _codex_log(path: Path, session_cwd: str | None) -> Path:
    meta_payload: dict = {"id": "0198f3a2-5d1e-7c4b-b6a0-2e9f8d7c6b5a"}
    if session_cwd is not None:
        meta_payload["cwd"] = session_cwd
    lines = [
        {"timestamp": "2026-12-08T05:00:00Z", "type": "session_meta", "payload": meta_payload},
        {
            "timestamp": "2026-12-08T05:01:00Z",
            "type": "event_msg",
            "payload": {
                "type": "error",
                "codex_error_info": "usage_limit_exceeded",
                "message": "You’ve hit your usage limit. Try again later.",
            },
        },
    ]
    path.write_text("".join(json.dumps(x) + "\n" for x in lines))
    return path


def _run_log_watch(repo: Path, log: Path, *extra: str):
    launched: list = []
    args = parse(
        "--agent", "codex", "--log", str(log), "--once", "--on-limit", "switch",
        "--to", "gemini", *extra, "--cwd", str(repo),
    )  # fmt: skip
    rc = watch.run(
        args,
        which=which_all,
        runner=lambda a, c: launched.append(a) or 0,
        loader=lambda a, c: None,
    )
    return rc, launched


def test_log_of_other_project_is_refused(repo, tmp_path, capsys):
    other = _git_repo(tmp_path / "project-a")
    log = _codex_log(tmp_path / "rollout.jsonl", str(other))
    rc, launched = _run_log_watch(repo, log)
    err_out = capsys.readouterr().err
    assert rc == 1
    assert launched == []
    assert not list((repo / ".hop").glob("pack-*"))
    assert str(other.resolve()) in err_out and str(repo.resolve()) in err_out
    assert "--force" in err_out


def test_log_of_other_project_with_force_warns_and_relays(repo, tmp_path, capsys):
    other = _git_repo(tmp_path / "project-a")
    log = _codex_log(tmp_path / "rollout.jsonl", str(other))
    rc, launched = _run_log_watch(repo, log, "--force")
    err_out = capsys.readouterr().err
    assert rc == 0 and len(launched) == 1
    assert "warning" in err_out and "--force" in err_out
    assert str(other.resolve()) in err_out


@pytest.mark.parametrize("where", ["same", "subdir"])
def test_log_of_same_project_relays(repo, tmp_path, capsys, where):
    scwd = repo
    if where == "subdir":
        scwd = repo / "sub"
        scwd.mkdir()
    log = _codex_log(tmp_path / "rollout.jsonl", str(scwd))
    rc, launched = _run_log_watch(repo, log)
    assert rc == 0 and len(launched) == 1
    assert "different project" not in capsys.readouterr().err


def test_log_without_cwd_relays(repo, tmp_path, capsys):
    log = _codex_log(tmp_path / "rollout.jsonl", None)
    rc, launched = _run_log_watch(repo, log)
    assert rc == 0 and len(launched) == 1


def test_adapter_polling_session_of_other_project_is_refused(repo, tmp_path, monkeypatch, capsys):
    other = _git_repo(tmp_path / "project-a")
    ev = LimitEvent(agent="claude", message="You've hit your session limit")
    sess = Session(agent="claude", session_id="s1", cwd=str(other), limit_events=[ev])
    monkeypatch.setattr(watch, "get_adapter", lambda n, root=None: FakeAdapter([sess]))
    launched: list = []
    args = parse("--agent", "claude", "--once", "--on-limit", "switch", "--to", "codex",
                 "--cwd", str(repo))  # fmt: skip
    rc = watch.run(args, which=which_all, runner=lambda a, c: launched.append(a) or 0)
    assert rc == 1 and launched == []
    assert "--force" in capsys.readouterr().err


def test_explicit_log_uses_its_session_even_when_another_is_newer(repo):
    sessions = Path(os.environ["CODEX_HOME"]) / "sessions" / "2026" / "12" / "08"
    sessions.mkdir(parents=True)

    def write(suffix, timestamp, goal):
        log = _codex_log(sessions / f"rollout-2026-12-08T05-00-00-{suffix}.jsonl", str(repo))
        header, limit = log.read_text().splitlines()
        header = json.loads(header)
        header["payload"]["id"] = suffix
        message = {
            "timestamp": timestamp,
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": goal}],
            },
        }
        limit = json.loads(limit)
        limit["timestamp"] = timestamp
        log.write_text("\n".join(json.dumps(row) for row in [header, message, limit]) + "\n")
        return log

    watched = write("0198f3a2-5d1e-7c4b-b6a0-2e9f8d7c6b5a", "2026-12-08T05:01:00Z", "Watched goal")
    write("0198f3a2-5d1e-7c4b-b6a0-2e9f8d7c6b5b", "2026-12-08T06:01:00Z", "Unrelated newer goal")
    assert (
        main(
            [
                "watch",
                "--agent",
                "codex",
                "--log",
                str(watched),
                "--once",
                "--on-limit",
                "pack",
                "--cwd",
                str(repo),
            ]
        )
        == 1
    )
    (path,) = (repo / ".hop").glob("pack-*.json")
    pack = json.loads(path.read_text())
    assert pack["facts"]["goal"] == "Watched goal"
    assert pack["session_id"] == "0198f3a2-5d1e-7c4b-b6a0-2e9f8d7c6b5a"
    assert "Unrelated newer goal" not in path.read_text()
