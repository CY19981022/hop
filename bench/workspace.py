"""Materialise a task repo and judge it with the hidden acceptance tests. OWNER: module H."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from bench.catalog import Task

ACCEPT_DIR = ".hopbench_accept"
_GIT = ["git", "-c", "user.name=Bench", "-c", "user.email=bench@example.invalid"]


def _git(cwd: Path, *args: str) -> None:
    subprocess.run([*_GIT, *args], cwd=cwd, check=True, capture_output=True)


def overlay(src: Path, dest: Path) -> None:
    """Copy the tree ``src`` over ``dest`` (files replaced, directories merged)."""
    if src.is_dir():
        shutil.copytree(src, dest, dirs_exist_ok=True)


def materialize(task: Task, dest: Path, *, with_wip: bool = True) -> Path:
    """Create ``dest`` as a git repo: ``repo/`` committed, ``wip/`` left as uncommitted changes."""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    overlay(task.repo_dir, dest)
    _git(dest, "init", "-q", "-b", "main")
    _git(dest, "add", ".")
    _git(dest, "commit", "-q", "-m", f"initial snapshot of {task.id}")
    if with_wip:
        if task.staged_dir.is_dir():
            overlay(task.staged_dir, dest)
            _git(dest, "add", "-A")
        overlay(task.wip_dir, dest)
        if task.setup_script.is_file():
            env = {**os.environ, "HOPBENCH_TASK_DIR": str(task.path)}
            subprocess.run(
                ["bash", str(task.setup_script)], cwd=dest, env=env, check=True, capture_output=True
            )
    return dest


def apply_solution(task: Task, work: Path) -> None:
    """Overlay the reference solution; run ``solution.sh`` too if present (e.g. to commit a merge)."""
    overlay(task.solution_dir, work)
    script = task.path / "solution.sh"
    if script.is_file():
        subprocess.run(["bash", str(script)], cwd=work, check=True, capture_output=True)


@dataclass
class Judgement:
    passed: bool
    n_passed: int
    n_failed: int
    output_tail: str

    def to_dict(self) -> dict:
        return asdict(self)


_N_PASSED = re.compile(r"(\d+) passed")
_N_FAILED = re.compile(r"(\d+) (?:failed|error)")


def judge(task: Task, work: Path, timeout: int = 120) -> Judgement:
    """Run the hidden acceptance tests against ``work``; the test dir is removed afterwards."""
    work = Path(work)
    acc = work / ACCEPT_DIR
    acc.mkdir(exist_ok=True)
    shutil.copy(task.accept_file, acc / "test_accept.py")
    env = {**os.environ, "PYTHONPATH": str(work), "PYTHONDONTWRITEBYTECODE": "1"}
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "-p",
        "no:cacheprovider",
        "--rootdir",
        str(work),
        ACCEPT_DIR,
    ]
    try:
        proc = subprocess.run(
            cmd, cwd=work, env=env, capture_output=True, text=True, timeout=timeout
        )
        out, rc = proc.stdout + proc.stderr, proc.returncode
    except subprocess.TimeoutExpired:
        out, rc = "acceptance run timed out", 124
    finally:
        shutil.rmtree(acc, ignore_errors=True)
    p, f = _N_PASSED.search(out), _N_FAILED.search(out)
    tail = "\n".join(out.strip().splitlines()[-15:])
    return Judgement(rc == 0, int(p.group(1)) if p else 0, int(f.group(1)) if f else 0, tail)


def run_visible_tests(work: Path, timeout: int = 120) -> bool:
    """Do the repo's own tests pass? (used only to sanity-check reference solutions)"""
    env = {**os.environ, "PYTHONPATH": str(work), "PYTHONDONTWRITEBYTECODE": "1"}
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return proc.returncode == 0


def verify_task(task: Task, scratch: Path) -> dict[str, bool]:
    """Self-check: the cut-off state fails acceptance, the reference solution passes it."""
    cut = materialize(task, scratch / "cutoff")
    sol = materialize(task, scratch / "solution")
    apply_solution(task, sol)
    return {
        "cutoff_fails": not judge(task, cut).passed,
        "solution_passes": judge(task, sol).passed,
        "solution_visible_tests_pass": run_visible_tests(sol),
    }
