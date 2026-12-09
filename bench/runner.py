"""Run the task x condition x repeat matrix on one agent and record the outcome. OWNER: module H."""

from __future__ import annotations

import json
import shutil
import tempfile
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from bench import CONDITIONS
from bench.agents import Agent, RunContext
from bench.catalog import Task
from bench.conditions import build_handoff, static_summary, summary_request
from bench.privacy import scrub, scrub_log
from bench.workspace import judge, materialize

SummaryFn = Callable[[Task], dict[str, Any]]


def key_of(rec: dict[str, Any]) -> tuple[str, str, int]:
    return rec["task"], rec["condition"], rec["rep"]


def make_agent_summarizer(agent: Agent, out_dir: Path, timeout: int, retries: int = 1) -> SummaryFn:
    """Summaries written by the same agent from the scripted transcript; cached per task on disk."""
    lock = threading.Lock()

    def summarize(task: Task) -> dict[str, Any]:
        cache = out_dir / "summaries" / f"{task.id}.json"
        with lock:
            if cache.exists():
                return json.loads(cache.read_text(encoding="utf-8"))
        res = None
        for _ in range(retries + 1):
            with tempfile.TemporaryDirectory(prefix="hopbench-sum-") as td:
                res = agent.run(
                    summary_request(task),
                    Path(td),
                    timeout,
                    RunContext(task=task, condition="summary-gen"),
                )
            if res.final_text.strip() and not res.error and not res.timed_out:
                break
        assert res is not None
        meta = {
            "task": task.id,
            "source": agent.name,
            "text": res.final_text.strip(),
            "duration_s": res.duration_s,
            "tokens": res.tokens,
            "steps": res.steps,
            "error": res.error,
            "timed_out": res.timed_out,
        }
        if meta["text"]:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(
                scrub(json.dumps(meta, indent=2, ensure_ascii=False) + "\n"), encoding="utf-8"
            )
        return meta

    return summarize


def static_summarizer(task: Task) -> dict[str, Any]:
    return {
        "task": task.id,
        "source": "static",
        "text": static_summary(task),
        "duration_s": 0.0,
        "tokens": {},
        "steps": 0,
        "error": None,
        "timed_out": False,
    }


def run_one(
    task: Task,
    condition: str,
    rep: int,
    agent: Agent,
    *,
    timeout: int,
    summarize: SummaryFn,
    keep_dir: Path | None = None,
) -> dict[str, Any]:
    """One cell of the matrix. Never raises: infrastructure problems end up in ``error``."""
    rec: dict[str, Any] = {
        "task": task.id,
        "category": task.category,
        "condition": condition,
        "rep": rep,
        "agent": agent.name,
        "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "error": None,
    }
    work = Path(tempfile.mkdtemp(prefix=f"hopbench-{task.id}-{condition}-"))
    try:
        materialize(task, work)
        summary = None
        if condition == "summary":
            smeta = summarize(task)
            rec["summary"] = {k: smeta[k] for k in ("source", "duration_s", "tokens", "error")}
            rec["summary"]["chars"] = len(smeta["text"])
            if not smeta["text"]:
                rec["error"] = f"summary generation failed: {smeta['error'] or 'empty summary'}"
                return rec
            summary = smeta["text"]
        handoff = build_handoff(condition, task, work, summary=summary)
        rec["prompt_chars"] = len(handoff.prompt)
        if handoff.pack_path:
            rec.update(
                session_source=handoff.session_source,
                pack_chars=handoff.pack_chars,
                hop_version=handoff.hop_version,
            )
        res = agent.run(handoff.prompt, work, timeout, RunContext(task=task, condition=condition))
        rec.update(res.to_dict())
        if res.error:
            rec["error"] = res.error
            return rec
        j = judge(task, work)
        rec["passed"] = j.passed
        rec["accept"] = {"passed": j.n_passed, "failed": j.n_failed}
        rec["accept_tail"] = j.output_tail
        if keep_dir is not None:
            keep_dir.mkdir(parents=True, exist_ok=True)
            stem = f"{task.id}.{condition}.r{rep}"
            (keep_dir / f"{stem}.log.jsonl").write_text(scrub_log(res.raw_log), encoding="utf-8")
            (keep_dir / f"{stem}.prompt.txt").write_text(scrub(handoff.prompt), encoding="utf-8")
            (keep_dir / f"{stem}.diff").write_text(scrub(_diff(work)), encoding="utf-8")
            if handoff.pack_path and Path(handoff.pack_path).exists():
                (keep_dir / f"{stem}.pack.md").write_text(
                    scrub(Path(handoff.pack_path).read_text(encoding="utf-8")), encoding="utf-8"
                )
    except Exception as e:  # recorded, not hidden
        rec["error"] = f"harness error: {type(e).__name__}: {e}"
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return rec


def _diff(work: Path) -> str:
    import subprocess

    p = subprocess.run(["git", "diff", "HEAD"], cwd=work, capture_output=True, text=True)
    return p.stdout


def run_matrix(
    tasks: list[Task],
    conditions: tuple[str, ...],
    repeats: int,
    agent: Agent,
    out_dir: Path,
    *,
    timeout: int = 900,
    workers: int = 3,
    summarize: SummaryFn | None = None,
    progress: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Run every missing cell (results.json is rewritten after each one, so runs can be resumed)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "results.json"
    doc = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"runs": []}
    done = {key_of(r) for r in doc["runs"] if not r.get("error")}
    doc["runs"] = [r for r in doc["runs"] if not r.get("error")]  # failed cells are retried
    summarize = summarize or make_agent_summarizer(agent, out_dir, timeout)
    cells = [
        (t, c, r)
        for r in range(repeats)
        for t in tasks
        for c in conditions
        if (t.id, c, r) not in done
    ]
    lock = threading.Lock()

    def work(cell: tuple[Task, str, int]) -> None:
        t, c, r = cell
        rec = run_one(
            t, c, r, agent, timeout=timeout, summarize=summarize, keep_dir=out_dir / "logs"
        )
        with lock:
            doc["runs"].append(rec)
            doc["runs"].sort(key=key_of)
            doc["meta"] = _meta(agent, tasks, conditions, repeats, timeout, out_dir)
            path.write_text(
                scrub(json.dumps(doc, indent=2, ensure_ascii=False) + "\n"), encoding="utf-8"
            )
        if progress:
            progress(rec)

    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        list(ex.map(work, cells))
    return doc


def _meta(
    agent: Agent,
    tasks: list[Task],
    conditions: tuple[str, ...],
    repeats: int,
    timeout: int,
    out_dir: Path,
) -> dict:
    import hop

    return {
        "agent": agent.name,
        "conditions": list(conditions or CONDITIONS),
        "repeats": repeats,
        "tasks": [t.id for t in tasks],
        "timeout_s": timeout,
        "hop_version": hop.__version__,
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "out_dir": str(out_dir),
    }
