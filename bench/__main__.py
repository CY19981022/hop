"""``python -m bench`` command line. OWNER: module H.

python -m bench list
python -m bench verify                      # every task: cut-off fails, reference solution passes
python -m bench export-session t01 DIR      # write the scripted session as Claude Code JSONL
python -m bench run --agent opencode --out bench/results/<name> [--tasks t01 t02] [--repeats 1]
python -m bench report bench/results/<name>
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

from bench import CONDITIONS, SCENARIOS, logstore, report, session_script
from bench.agents import get_agent
from bench.audit import audit_dir, render, run_logs
from bench.catalog import load_tasks
from bench.privacy import scrub_tree
from bench.runner import run_matrix, static_summarizer
from bench.workspace import verify_task


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m bench",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    sub.add_parser("verify")
    ex = sub.add_parser("export-session")
    ex.add_argument("task")
    ex.add_argument("out")
    ex.add_argument("--cwd", default="/home/dev/project")
    r = sub.add_parser("run")
    r.add_argument("--agent", default="opencode")
    r.add_argument("--agent-config", type=Path, help="JSON for a custom command agent")
    r.add_argument("--model", default=None)
    r.add_argument("--out", type=Path, required=True)
    r.add_argument("--tasks", nargs="*")
    r.add_argument("--conditions", nargs="*", default=list(CONDITIONS), choices=CONDITIONS)
    r.add_argument(
        "--scenario",
        choices=sorted(SCENARIOS),
        help="shortcut for --conditions: standard=none,summary,hop; summary-unavailable=none,log-tail,hop",
    )
    r.add_argument("--repeats", type=int, default=1)
    r.add_argument("--workers", type=int, default=3)
    r.add_argument("--timeout", type=int, default=900)
    r.add_argument("--summary-source", choices=["agent", "static"], default="agent")
    aw = sub.add_parser("audit-web", help="list run logs in a results dir that used the network")
    aw.add_argument("out", type=Path)
    sc = sub.add_parser("scrub", help="collapse /home/<user> paths in a results dir to ~")
    sc.add_argument("out", type=Path)
    pl = sub.add_parser("pack-logs", help="move <dir>/logs/ into a reproducible <dir>/logs.tar.gz")
    pl.add_argument("out", type=Path, nargs="+")
    xl = sub.add_parser(
        "extract-logs", help="unpack <dir>/logs.tar.gz into <dir>/logs/ for reading"
    )
    xl.add_argument("out", type=Path, nargs="+")
    xl.add_argument(
        "--dest", type=Path, help="write here instead of <out>/logs (single <out> only)"
    )
    rp = sub.add_parser("report")
    rp.add_argument("out", type=Path)
    rp.add_argument(
        "--baseline",
        type=Path,
        help="older results dir to compare against (stored in results.json as `compare`)",
    )
    rp.add_argument(
        "--condition", default=None, help="condition compared with --baseline (default hop)"
    )
    rp.add_argument("--note", default=None, help="free text shown above the comparison table")
    a = ap.parse_args(argv)

    if a.cmd == "list":
        for t in load_tasks():
            print(f"{t.id:28} {t.category:17} {t.title}")
        return 0
    if a.cmd == "verify":
        bad = 0
        for t in load_tasks():
            with tempfile.TemporaryDirectory() as td:
                res = verify_task(t, Path(td))
            ok = all(res.values())
            bad += not ok
            print(f"{'ok  ' if ok else 'FAIL'} {t.id} {res}")
        return 1 if bad else 0
    if a.cmd == "export-session":
        (task,) = load_tasks(only=[a.task])
        p = session_script.write_claude_session(
            session_script.load_script(task.session_file), a.cwd, Path(a.out)
        )
        print(p)
        return 0
    if a.cmd == "run":
        kw = {"model": a.model} if a.agent == "opencode" and a.model else {}
        agent = get_agent(a.agent, a.agent_config, **kw)
        ok, why = agent.available()
        if not ok:
            print(f"agent {agent.name} unavailable: {why}", file=sys.stderr)
            return 2
        tasks = load_tasks(only=a.tasks)
        conditions = SCENARIOS[a.scenario] if a.scenario else tuple(a.conditions)
        summ = static_summarizer if a.summary_source == "static" else None

        def progress(rec: dict) -> None:
            st = (
                "ERROR " + rec["error"][:80]
                if rec.get("error")
                else ("PASS" if rec["passed"] else "fail")
            )
            print(
                f"[{rec['task']} {rec['condition']:7} #{rec['rep']}] {st} {rec.get('duration_s', 0)}s steps={rec.get('steps')}",
                flush=True,
            )

        doc = run_matrix(
            tasks,
            conditions,
            a.repeats,
            agent,
            a.out,
            timeout=a.timeout,
            workers=a.workers,
            summarize=summ,
            progress=progress,
        )
        (a.out / "results.md").write_text(report.render_markdown(doc), encoding="utf-8")
        (a.out / "summary.json").write_text(
            json.dumps(report.summarize(doc), indent=2) + "\n", encoding="utf-8"
        )
        print(report.render_markdown(doc))
        return 0
    if a.cmd == "audit-web":
        print(render(audit_dir(a.out), len(run_logs(a.out))))
        return 0
    if a.cmd == "pack-logs":
        for d in a.out:
            arc = logstore.pack_logs(d)
            print(f"{arc}: packed" if arc else f"{d}: no logs")
        return 0
    if a.cmd == "extract-logs":
        if a.dest is not None and len(a.out) != 1:
            ap.error("--dest needs exactly one <out>")
        for d in a.out:
            n = logstore.extract_logs(d, a.dest)
            print(f"{a.dest or d / 'logs'}: {n} file(s)")
        return 0
    if a.cmd == "scrub":
        print(f"{scrub_tree(a.out)} file(s) rewritten")
        return 0
    if a.cmd == "report":
        rp_path = a.out / "results.json"
        doc = json.loads(rp_path.read_text(encoding="utf-8"))
        if a.baseline is not None:
            cmp = doc.setdefault("compare", {})
            cmp["baseline"] = a.baseline.as_posix()
            cmp["condition"] = a.condition or cmp.get("condition", "hop")
            if a.note is not None:
                cmp["note"] = a.note
            rp_path.write_text(
                json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )
        base, web = None, {}
        if doc.get("compare"):
            bdir = Path(doc["compare"]["baseline"])
            base = json.loads((bdir / "results.json").read_text(encoding="utf-8"))
            web = {
                "web_new": set(audit_dir(a.out)),
                "web_base": set(audit_dir(bdir)),
            }
        md = report.render_markdown(doc, base, **web)
        (a.out / "results.md").write_text(md, encoding="utf-8")
        (a.out / "summary.json").write_text(
            json.dumps(report.summarize(doc), indent=2) + "\n", encoding="utf-8"
        )
        print(md)
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
