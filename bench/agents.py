"""Pluggable receiving agents. OWNER: module H.

An agent is anything with ``name``, ``available()`` and ``run(prompt, workdir, timeout, ctx)``.
Built in:

* ``opencode``  - real runs through ``opencode run --format json`` with a throw-away HOME and the
  anonymous built-in model (the only agent that works without an account; see docs/dev-env.md).
* ``claude`` / ``codex`` / ``gemini`` - **interface only**: the headless argv is declared but the
  benchmark never runs them (they need a login). Enable a custom command with ``--agent-config``.
* ``command``   - generic: an argv template from a JSON file (``{prompt}``, ``{workdir}`` placeholders).
* ``null`` / ``oracle`` - deterministic test doubles: do nothing / apply the reference solution.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol

from bench.workspace import apply_solution

DEFAULT_OPENCODE = "/workspace/hop-agent-clis/opencode/node_modules/.bin/opencode"


@dataclass
class RunContext:
    task: Any = None  # bench.tasks.Task (only the oracle looks at it)
    condition: str = ""


@dataclass
class AgentResult:
    exit_code: int | None = None
    timed_out: bool = False
    duration_s: float = 0.0
    tokens: dict[str, int] = field(
        default_factory=dict
    )  # total, input, output, reasoning, cache_read
    steps: int = 0  # model round-trips (step_finish events)
    tool_calls: int = 0
    final_text: str = ""
    error: str | None = None  # infrastructure failure (agent could not run), not a wrong answer
    raw_log: str = ""

    def to_dict(self, with_log: bool = False) -> dict:
        d = asdict(self)
        if not with_log:
            d.pop("raw_log")
        return d


class Agent(Protocol):
    name: str

    def available(self) -> tuple[bool, str]: ...

    def run(self, prompt: str, workdir: Path, timeout: int, ctx: RunContext) -> AgentResult: ...


# ----------------------------------------------------------------------------- parsing


def parse_opencode_events(stdout: str) -> dict[str, Any]:
    """Token / step / tool counts and the final text from ``opencode run --format json`` output."""
    tokens = {"total": 0, "input": 0, "output": 0, "reasoning": 0, "cache_read": 0}
    steps = tools = 0
    text = ""
    for line in stdout.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        part = ev.get("part") or {}
        if ev.get("type") == "step_finish":
            steps += 1
            t = part.get("tokens") or {}
            tokens["total"] += int(t.get("total") or 0)
            tokens["input"] += int(t.get("input") or 0)
            tokens["output"] += int(t.get("output") or 0)
            tokens["reasoning"] += int(t.get("reasoning") or 0)
            tokens["cache_read"] += int((t.get("cache") or {}).get("read") or 0)
        elif ev.get("type") == "tool_use":
            tools += 1
        elif ev.get("type") == "text" and part.get("text"):
            text = part["text"]
    return {"tokens": tokens, "steps": steps, "tool_calls": tools, "final_text": text}


# ----------------------------------------------------------------------------- real agents


def _run_process(
    argv: list[str], cwd: Path, env: dict[str, str], timeout: int
) -> tuple[int | None, bool, str, str, float]:
    t0 = time.monotonic()
    try:
        p = subprocess.run(
            argv,
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
        return p.returncode, False, p.stdout, p.stderr, time.monotonic() - t0
    except subprocess.TimeoutExpired as e:
        out = e.stdout.decode() if isinstance(e.stdout, bytes) else (e.stdout or "")
        err = e.stderr.decode() if isinstance(e.stderr, bytes) else (e.stderr or "")
        return None, True, out, err, time.monotonic() - t0


def sandbox_argv(workdir: Path, home: str, ro_paths: list[str]) -> list[str]:
    """bubblewrap prefix: the agent sees only system dirs (read-only), the tools it needs (read-only),
    its own work dir and temp HOME (read-write) and an empty /tmp - no other runs, no reference solutions,
    no user files. Network stays on (the hosted model is remote)."""
    argv = [
        "bwrap",
        "--die-with-parent",
        "--unshare-pid",
        "--unshare-ipc",
        "--ro-bind",
        "/usr",
        "/usr",
        "--symlink",
        "usr/bin",
        "/bin",
        "--symlink",
        "usr/lib",
        "/lib",
        "--symlink",
        "usr/lib64",
        "/lib64",
        "--ro-bind",
        "/etc",
        "/etc",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
    ]
    for p in dict.fromkeys(ro_paths):
        argv += ["--ro-bind", p, p]
    argv += ["--bind", str(workdir), str(workdir), "--bind", home, home, "--chdir", str(workdir)]
    return argv


def _python_roots() -> list[str]:
    """Install prefixes of every hop in sys.executable's symlink chain (venv -> uv/pyenv python)."""
    roots, p = [], Path(sys.executable)
    for _ in range(10):
        if not p.is_symlink():
            break
        t = Path(os.readlink(p))
        p = t if t.is_absolute() else p.parent / t
        roots.append(str(p.parents[1]))
    roots.append(str(Path(sys.executable).resolve().parents[1]))
    return roots


class OpenCodeAgent:
    """Real OpenCode run in a throw-away HOME; only synthetic prompts/repos must be passed in."""

    name = "opencode"

    def __init__(
        self, binary: str | None = None, model: str | None = None, sandbox: bool | None = None
    ) -> None:
        self.binary = binary or os.environ.get("HOP_BENCH_OPENCODE") or DEFAULT_OPENCODE
        self.model = model
        # default: sandboxed whenever bubblewrap exists; HOP_BENCH_NO_SANDBOX=1 opts out (not for published runs)
        self.sandbox = (
            sandbox if sandbox is not None else (os.environ.get("HOP_BENCH_NO_SANDBOX") != "1")
        )

    def available(self) -> tuple[bool, str]:
        if not (Path(self.binary).exists() or shutil.which(self.binary)):
            return False, f"opencode binary not found at {self.binary} (set HOP_BENCH_OPENCODE)"
        if self.sandbox and shutil.which("bwrap") is None:
            return False, "bubblewrap (bwrap) not found; install it or set HOP_BENCH_NO_SANDBOX=1"
        return True, self.binary

    def run(self, prompt: str, workdir: Path, timeout: int, ctx: RunContext) -> AgentResult:
        ok, why = self.available()
        if not ok:
            return AgentResult(error=why)
        with tempfile.TemporaryDirectory(prefix="hopbench-home-") as home:
            env = {
                "HOME": home,
                "XDG_DATA_HOME": f"{home}/.local/share",
                "XDG_CONFIG_HOME": f"{home}/.config",
                "XDG_CACHE_HOME": f"{home}/.cache",
                "XDG_STATE_HOME": f"{home}/.local/state",
                "PATH": f"{Path(sys.executable).parent}:/usr/local/bin:/usr/bin:/bin",
                "CI": "1",
                "LANG": "C.UTF-8",
            }
            argv = [self.binary, "run", "--format", "json", "--auto", "--dir", str(workdir)]
            if self.model:
                argv += ["--model", self.model]
            argv.append(prompt)
            if self.sandbox:
                ro = [
                    str(Path(self.binary).resolve().parents[2]),
                    str(Path(self.binary).parents[2]),
                    str(Path(sys.prefix)),
                    *_python_roots(),
                ]
                argv = [*sandbox_argv(workdir, home, ro), *argv]
            rc, to, out, err, dt = _run_process(argv, workdir, env, timeout)
        parsed = parse_opencode_events(out)
        res = AgentResult(
            exit_code=rc, timed_out=to, duration_s=round(dt, 2), raw_log=out, **parsed
        )
        if to and parsed["steps"] <= 1:
            res.error = f"opencode timed out after {timeout}s with {parsed['steps']} model step(s) (endpoint stall)"
        elif rc not in (0, None) and not parsed["steps"]:
            res.error = f"opencode exited {rc} without any model step: {err.strip()[-300:]}"
        return res


@dataclass
class CommandAgent:
    """Generic agent from a JSON config: ``{"name": ..., "argv": ["tool", "-p", "{prompt}"], "env": {...}}``."""

    name: str
    argv: list[str]
    env: dict[str, str] = field(default_factory=dict)
    parser: str = "plain"  # "plain" | "opencode-json"
    disabled_reason: str | None = None

    @classmethod
    def from_file(cls, path: Path) -> CommandAgent:
        return cls(**json.loads(Path(path).read_text(encoding="utf-8")))

    def available(self) -> tuple[bool, str]:
        if self.disabled_reason:
            return False, self.disabled_reason
        if shutil.which(self.argv[0]) is None:
            return False, f"{self.argv[0]!r} not on PATH"
        return True, self.argv[0]

    def run(self, prompt: str, workdir: Path, timeout: int, ctx: RunContext) -> AgentResult:
        ok, why = self.available()
        if not ok:
            return AgentResult(error=why)
        argv = [a.replace("{prompt}", prompt).replace("{workdir}", str(workdir)) for a in self.argv]
        env = {**os.environ, **self.env}
        rc, to, out, _err, dt = _run_process(argv, workdir, env, timeout)
        parsed = (
            parse_opencode_events(out)
            if self.parser == "opencode-json"
            else {"final_text": out[-500:]}
        )
        return AgentResult(
            exit_code=rc, timed_out=to, duration_s=round(dt, 2), raw_log=out, **parsed
        )


_NEEDS_LOGIN = (
    "interface only: needs an account login, never run by this benchmark (see bench/README.md)"
)


def _interface_only(name: str, argv: list[str]) -> CommandAgent:
    return CommandAgent(name=name, argv=argv, disabled_reason=_NEEDS_LOGIN)


# ----------------------------------------------------------------------------- test doubles


class NullAgent:
    """Does nothing: measures the 'agent gave up / did not edit' floor."""

    name = "null"

    def available(self) -> tuple[bool, str]:
        return True, "builtin"

    def run(self, prompt: str, workdir: Path, timeout: int, ctx: RunContext) -> AgentResult:
        return AgentResult(exit_code=0, final_text="(null agent: no changes)", steps=1)


class OracleAgent:
    """Applies the task's reference solution: verifies the harness end to end."""

    name = "oracle"

    def available(self) -> tuple[bool, str]:
        return True, "builtin"

    def run(self, prompt: str, workdir: Path, timeout: int, ctx: RunContext) -> AgentResult:
        apply_solution(ctx.task, workdir)
        return AgentResult(exit_code=0, final_text="(oracle: reference solution applied)", steps=1)


def get_agent(name: str, config: Path | None = None, **kw: Any) -> Agent:
    if config is not None:
        return CommandAgent.from_file(config)
    registry: dict[str, Any] = {
        "opencode": lambda: OpenCodeAgent(**kw),
        "claude": lambda: _interface_only(
            "claude", ["claude", "-p", "{prompt}", "--dangerously-skip-permissions"]
        ),
        "codex": lambda: _interface_only("codex", ["codex", "exec", "--full-auto", "{prompt}"]),
        "gemini": lambda: _interface_only("gemini", ["gemini", "--yolo", "-p", "{prompt}"]),
        "null": NullAgent,
        "oracle": OracleAgent,
    }
    try:
        return registry[name]()
    except KeyError:
        raise KeyError(f"unknown agent {name!r}; known: {', '.join(registry)}") from None
