"""Test status: last test run of the session, detection from shell calls, optional re-run.

OWNER: module E.

Order of preference for ``HandoffPack.last_test_run``:

1. ``--rerun-tests``: the suite is executed now in the repo (``source="repo"``) - ground truth;
2. the adapter's own ``Session.test_runs[-1]`` (``source="session"``);
3. a test command found among the session's shell tool calls (fallback when an adapter did not
   fill ``test_runs``), with its output parsed for pass/fail counts.

Re-running executes project code, so it is strictly opt-in (never done by default).
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import shlex
import signal
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from hop.model import Message, Session, TestRun
from hop.pack.clock import now_rfc3339

OUTPUT_TAIL_LINES = 40
OUTPUT_TAIL_LINE_CHARS = 400
RERUN_TIMEOUT = 300.0

_SHELL_TOOLS = {
    "bash",
    "shell",
    "sh",
    "run_shell_command",
    "exec_command",
    "local_shell",
    "container.exec",
    "execute_bash",
    "terminal",
    "run_command",
    "bash_command",
}
_CMD_KEYS = ("command", "cmd", "script", "input")

_RUNNERS = (
    r"pytest|py\.test|tox|nox|jest|vitest|mocha|ctest|rspec|phpunit|"
    r"(?:npm|yarn|pnpm|bun)(?:\s+run)?\s+test(?::\w+)?|"
    r"python[\d.]*\s+-m\s+(?:pytest|unittest)|"
    r"cargo\s+(?:test|nextest)|go\s+test|dotnet\s+test|mix\s+test|swift\s+test|deno\s+test|"
    r"(?:\./)?(?:mvnw?|gradlew?)\s+(?:\S+\s+)*?(?:test|verify)|make\s+(?:test|check|tests)"
)
_WRAPPERS = (
    r"(?:(?:uv|poetry|pipenv|hatch)\s+run\s+|npx\s+|pnpm\s+exec\s+|bunx\s+|bundle\s+exec\s+)*"
)
_TEST_CMD = re.compile(rf"^{_WRAPPERS}(?:[\w./~-]*/)?(?:{_RUNNERS})(?:\s|$)")
_SEGMENT_SPLIT = re.compile(r"&&|\|\||;|\n|\|")
_ENV_PREFIX = re.compile(r"^(?:\w+=\S*\s+)+")


def _tail(text: str | None, n: int = OUTPUT_TAIL_LINES) -> str:
    if not text:
        return ""
    lines = text.strip("\n").splitlines()[-n:]
    return "\n".join(ln[:OUTPUT_TAIL_LINE_CHARS] for ln in lines)


def is_test_command(command: str) -> bool:
    """True if some segment of a shell command line invokes a known test runner."""
    for seg in _SEGMENT_SPLIT.split(command):
        seg = _ENV_PREFIX.sub("", seg.strip())
        if _TEST_CMD.match(seg):
            return True
    return False


def _command_of(args: dict) -> str:
    for key in _CMD_KEYS:
        v = args.get(key)
        if isinstance(v, list) and v and all(isinstance(x, str) for x in v):
            # codex style argv: ["bash", "-lc", "pytest -q"]
            v = v[-1] if len(v) >= 3 and v[1] in ("-c", "-lc") else shlex.join(v)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


# --------------------------------------------------------------------------- output parsing

_COUNT = re.compile(r"(\d+)\s+(failed|passed|errors?|skipped|xfailed|xpassed|deselected)\b")


def parse_test_output(text: str) -> tuple[int | None, int | None, str]:
    """Best-effort ``(passed, failed, one_line_summary)`` from a runner's output."""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    if not lines:
        return None, None, ""
    # cargo: one "test result:" line per test binary -> sum them
    cargo = [
        re.search(r"test result: (\w+)\. (\d+) passed; (\d+) failed", ln)
        for ln in lines
        if ln.startswith("test result:")
    ]
    cargo = [m for m in cargo if m]
    if cargo:
        p, f = sum(int(m.group(2)) for m in cargo), sum(int(m.group(3)) for m in cargo)
        return p, f, f"cargo test: {p} passed, {f} failed"
    for ln in reversed(lines):  # pytest / jest / vitest summary lines
        if ("passed" in ln or "failed" in ln or "error" in ln) and _COUNT.search(ln):
            counts: dict[str, int] = {}
            for n, kind in _COUNT.findall(ln):
                counts[kind.rstrip("s") if kind.startswith("error") else kind] = int(n)
            failed = counts.get("failed", 0) + counts.get("error", 0)
            return counts.get("passed", 0), failed, ln.strip("= ")
    for i, ln in enumerate(lines):  # unittest
        m = re.match(r"Ran (\d+) tests? in", ln)
        if m:
            total = int(m.group(1))
            tail = " ".join(lines[i + 1 : i + 3])
            fm = re.search(r"FAILED \((.*?)\)", tail)
            nfail = sum(int(x) for x in re.findall(r"=(\d+)", fm.group(1))) if fm else 0
            return total - nfail, nfail, f"{ln}; {'FAILED (' + fm.group(1) + ')' if fm else 'OK'}"
    ok = [ln for ln in lines if re.match(r"ok\s+\S+", ln)]
    bad = [ln for ln in lines if re.match(r"FAIL\s+\S+", ln)]
    if ok or bad:  # go test
        return len(ok), len(bad), f"go test: {len(ok)} ok, {len(bad)} failed packages"
    return None, None, lines[-1][:200]


def enrich(run: TestRun) -> TestRun:
    """Fill missing counts/summary of an adapter-provided run from its output tail."""
    if run.output_tail and (run.passed is None or run.failed is None or not run.summary):
        p, f, summary = parse_test_output(run.output_tail)
        if run.passed is None:
            run.passed = p
        if run.failed is None:
            run.failed = f
        run.summary = run.summary or summary
    run.output_tail = _tail(run.output_tail)
    return run


def is_failing(run: TestRun | None) -> bool:
    if run is None:
        return False
    return bool(run.failed) or (run.exit_code not in (None, 0))


# --------------------------------------------------------------------------- from the session


def detect_from_messages(messages: Sequence[Message]) -> TestRun | None:
    """Most recent test-runner invocation among the shell tool calls of ``messages``."""
    found: TestRun | None = None
    for m in messages:
        for tc in m.tool_calls:
            if tc.name.lower() not in _SHELL_TOOLS:
                continue
            cmd = _command_of(tc.arguments)
            if not cmd or not is_test_command(cmd):
                continue
            code = tc.exit_code if tc.exit_code is not None else (1 if tc.is_error else None)
            run = TestRun(
                command=cmd,
                exit_code=code,
                output_tail=_tail(tc.result),
                timestamp=tc.timestamp or m.timestamp,
                source="session",
            )
            found = enrich(run)
    return found


def last_test_run(session: Session | None) -> TestRun | None:
    """The session's most recent test run (adapter-provided, else detected from tool calls)."""
    if session is None:
        return None
    if session.test_runs:
        return enrich(dataclasses.replace(session.test_runs[-1]))
    return detect_from_messages(session.messages)


# --------------------------------------------------------------------------- from the repo


def detect_test_command(cwd: Path) -> list[str] | None:
    """Guess the project's test command from its files (None when nothing recognisable)."""
    cwd = Path(cwd)
    if (cwd / "package.json").is_file():
        try:
            scripts = json.loads((cwd / "package.json").read_text(encoding="utf-8")).get(
                "scripts", {}
            )
        except (OSError, ValueError):
            scripts = {}
        if isinstance(scripts, dict) and "test" in scripts:
            return ["npm", "test", "--silent"]
    py_markers = ("pytest.ini", "tox.ini", "setup.cfg", "pyproject.toml", "conftest.py")
    if any((cwd / m).exists() for m in py_markers) or (cwd / "tests").is_dir():
        venv_py = cwd / ".venv" / "bin" / "python"
        py = str(venv_py) if venv_py.exists() else (sys.executable or "python3")
        return [py, "-m", "pytest", "-q"]
    if (cwd / "Cargo.toml").is_file():
        return ["cargo", "test", "--quiet"]
    if (cwd / "go.mod").is_file():
        return ["go", "test", "./..."]
    mk = cwd / "Makefile"
    if mk.is_file() and re.search(r"^test\s*:", mk.read_text(errors="replace"), re.M):
        return ["make", "test"]
    return None


def rerun_tests(
    cwd: Path, command: str | Sequence[str] | None = None, *, timeout: float = RERUN_TIMEOUT
) -> TestRun:
    """Execute the test suite in ``cwd`` and return a ``source="repo"`` :class:`TestRun`.

    ``command`` may be a string (split with shlex, no shell), an argv list, or None to
    auto-detect. Never raises: failures to start / timeouts are reported in ``summary``.
    """
    cwd = Path(cwd)
    argv = shlex.split(command) if isinstance(command, str) else list(command or [])
    if not argv:
        guess = detect_test_command(cwd)
        if guess is None:
            return TestRun(
                command="",
                summary="no test command detected; pass one explicitly",
                source="repo",
                timestamp=_now(),
            )
        argv = guess
    shown = shlex.join(argv)
    try:
        proc = subprocess.Popen(
            argv,
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            start_new_session=os.name
            == "posix",  # own process group so a timeout kills children too
        )
    except OSError as e:
        return TestRun(
            command=shown, summary=f"could not start: {e}", source="repo", timestamp=_now()
        )
    try:
        out_b, err_b = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        out_b, err_b = proc.communicate()
        out = _decode(out_b) + ("\n" + _decode(err_b) if err_b else "")
        return TestRun(
            command=shown,
            summary=f"timed out after {timeout:g}s",
            output_tail=_tail(out),
            source="repo",
            timestamp=_now(),
        )
    except OSError as e:
        return TestRun(
            command=shown, summary=f"could not start: {e}", source="repo", timestamp=_now()
        )
    out = _decode(out_b) + ("\n" + _decode(err_b) if err_b else "")
    passed, failed, summary = parse_test_output(out)
    return TestRun(
        command=shown,
        exit_code=proc.returncode,
        passed=passed,
        failed=failed,
        summary=summary or f"exit code {proc.returncode}",
        output_tail=_tail(out),
        timestamp=_now(),
        source="repo",
    )


def _decode(data: bytes | str | None) -> str:
    if data is None:
        return ""
    return data if isinstance(data, str) else data.decode("utf-8", "replace")


def _kill_tree(proc: subprocess.Popen) -> None:
    """Kill the test process *and its children* (pytest-xdist workers, npm -> node, ...)."""
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGKILL)  # pid == pgid: start_new_session made it the leader
        else:  # pragma: no cover - windows
            proc.kill()
    except (ProcessLookupError, PermissionError, OSError):
        pass


def _now() -> str:
    return now_rfc3339()
