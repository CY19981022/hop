"""Aggregate ``results.json`` into a markdown report (and a compact summary dict). OWNER: module H."""

from __future__ import annotations

import math
from statistics import mean
from typing import Any

from bench import CONDITIONS


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% Wilson score interval for k successes out of n (honest about tiny samples)."""
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, centre - half), min(1.0, centre + half))


def _valid(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [r for r in runs if not r.get("error") and "passed" in r]


def summarize(doc: dict[str, Any]) -> dict[str, Any]:
    """Per-condition (all tasks and per category) completion, cost and time statistics."""
    runs = doc["runs"]
    conds = [c for c in CONDITIONS if any(r["condition"] == c for r in runs)]
    out: dict[str, Any] = {"conditions": {}, "errors": {}, "tasks": {}}
    if doc.get("superseded"):
        out["superseded"] = doc["superseded"]
    for c in conds:
        rs = [r for r in runs if r["condition"] == c]
        ok = _valid(rs)
        out["errors"][c] = len(rs) - len(ok)
        for label, subset in (
            ("all", ok),
            *[
                (cat, [r for r in ok if r["category"] == cat])
                for cat in sorted({r["category"] for r in ok})
            ],
        ):
            n, k = len(subset), sum(1 for r in subset if r["passed"])
            lo, hi = wilson(k, n)
            out["conditions"].setdefault(c, {})[label] = {
                "n": n,
                "completed": k,
                "rate": (k / n if n else None),
                "ci95": [round(lo, 3), round(hi, 3)],
                "timeouts": sum(1 for r in subset if r.get("timed_out")),
                "mean_duration_s": round(mean(r["duration_s"] for r in subset), 1) if n else None,
                "mean_steps": round(mean(r["steps"] for r in subset), 1) if n else None,
                "mean_tool_calls": round(mean(r["tool_calls"] for r in subset), 1) if n else None,
                "mean_tokens_total": round(mean(r["tokens"].get("total", 0) for r in subset))
                if n
                else None,
                "mean_tokens_io": round(
                    mean(
                        r["tokens"].get("input", 0)
                        + r["tokens"].get("output", 0)
                        + r["tokens"].get("reasoning", 0)
                        for r in subset
                    )
                )
                if n
                else None,
            }
    for tid in sorted({r["task"] for r in runs}):
        row: dict[str, Any] = {}
        for c in conds:
            rs = _valid([r for r in runs if r["task"] == tid and r["condition"] == c])
            row[c] = f"{sum(1 for r in rs if r['passed'])}/{len(rs)}" if rs else "-"
        out["tasks"][tid] = row
    return out


def _pct(x: float | None) -> str:
    return "-" if x is None else f"{round(100 * x)}%"


def _cell(rs: list[dict[str, Any]]) -> str:
    ok = sum(1 for r in rs if r["passed"])
    lo, hi = wilson(ok, len(rs))
    return f"{ok}/{len(rs)} ({round(100 * lo)}-{round(100 * hi)}%)"


def _avg(rs: list[dict[str, Any]], f: Any) -> str:
    return f"{mean(f(r) for r in rs):.1f}" if rs else "-"


def _io(r: dict[str, Any]) -> float:
    t = r["tokens"]
    return (t.get("input", 0) + t.get("output", 0) + t.get("reasoning", 0)) / 1000


def compare_markdown(
    doc: dict[str, Any],
    base: dict[str, Any],
    *,
    web_new: set[str] | None = None,
    web_base: set[str] | None = None,
) -> str:
    """Before/after table for the ``compare`` condition: ``base`` (older Hop) vs ``doc`` (newer Hop).

    ``web_*`` = run stems (``task.condition.rN``) that used the network; those cells are marked ``†``.
    """
    cmp = doc["compare"]
    cond = cmp.get("condition", "hop")
    web_new, web_base = web_new or set(), web_base or set()

    def pick(d: dict[str, Any]) -> list[dict[str, Any]]:
        tasks = {r["task"] for r in doc["runs"]}
        return _valid([r for r in d["runs"] if r["condition"] == cond and r["task"] in tasks])

    new, old = pick(doc), pick(base)
    cats = {r["task"]: r["category"] for r in new}

    def web(rs: list[dict[str, Any]], w: set[str]) -> str:
        n = sum(1 for r in rs if f"{r['task']}.{r['condition']}.r{r['rep']}" in w)
        return f" †{n}" if n else ""

    lines = [
        f"## Before / after: `{cond}` with older vs newer Hop pack",
        "",
        f"Baseline: `{cmp['baseline']}` (its `{cond}` runs; pack from the older Hop). This directory re-ran **only the "
        f"`{cond}` condition**; `none`, `summary` and `log-tail` were not re-run, so the baseline rows are the only "
        "ones for those. Cells: accepted/valid (Wilson 95% CI); `†n` = n runs in that cell used the network.",
    ]
    if cmp.get("note"):
        lines += ["", cmp["note"]]
    lines += [
        "",
        "| task | category | before | after | steps b→a | tokens total k b→a | tokens in+out k b→a |",
        "|---|---|---|---|---|---|---|",
    ]

    def row(label: str, cat: str, o: list[dict[str, Any]], n: list[dict[str, Any]]) -> str:
        return (
            f"| {label} | {cat} | {_cell(o)}{web(o, web_base)} | {_cell(n)}{web(n, web_new)} | "
            f"{_avg(o, lambda r: r['steps'])}→{_avg(n, lambda r: r['steps'])} | "
            f"{_avg(o, lambda r: r['tokens']['total'] / 1000)}→{_avg(n, lambda r: r['tokens']['total'] / 1000)} | "
            f"{_avg(o, _io)}→{_avg(n, _io)} |"
        )

    for tid in sorted(cats):
        lines.append(
            row(
                tid,
                cats[tid],
                [r for r in old if r["task"] == tid],
                [r for r in new if r["task"] == tid],
            )
        )
    for cat in sorted(set(cats.values())):
        lines.append(
            row(
                f"**{cat}**",
                "(category)",
                [r for r in old if cats.get(r["task"]) == cat],
                [r for r in new if cats.get(r["task"]) == cat],
            )
        )
    lines.append(row("**all**", "(all)", old, new))
    pc = doc.get("pack_check")
    if pc:
        lines += [
            "",
            "### Deterministic pack check (key fact present in the pack?)",
            "",
            "| task | fact | old pack | new pack |",
            "|---|---|---|---|",
        ]
        for tid, facts in pc.items():
            for fact, v in facts.items():
                f = lambda b: "yes" if b else "no"  # noqa: E731
                lines.append(f"| {tid} | {fact} | {f(v['old'])} | {f(v['new'])} |")
    return "\n".join(lines) + "\n"


def render_markdown(
    doc: dict[str, Any], base: dict[str, Any] | None = None, **web: set[str] | None
) -> str:
    s = summarize(doc)
    meta = doc.get("meta", {})
    runs = doc["runs"]
    cats = {r["task"]: r["category"] for r in runs}
    lines = [
        f"# Hop benchmark results - agent `{meta.get('agent', '?')}`",
        "",
        f"- hop {meta.get('hop_version', '?')} · repeats per cell: {meta.get('repeats', '?')} · "
        f"tasks: {len(meta.get('tasks', []))} · per-run timeout: {meta.get('timeout_s', '?')}s · updated {meta.get('updated_at', '?')}",
        "- **Small sample, single model, few repeats per cell: differences are indicative, not statistically established.** See bench/README.md.",
        "",
    ]
    if doc.get("compare"):
        c = doc["compare"]
        lines += [
            f"> **Only the `{c.get('condition', 'hop')}` condition was re-run here** (newer Hop pack). The other "
            f"conditions are in `{c['baseline']}` (older main); see the before/after section at the end.",
            "",
        ]
    if doc.get("superseded"):
        sup = doc["superseded"]
        lines += [f"> **SUPERSEDED** by `{sup['by']}`: {sup['reason']}", ""]
    for label, title in (
        ("all", "All tasks"),
        (
            "session-critical",
            "Session-critical tasks (key requirement only appears in the session)",
        ),
        (
            "git-state",
            "Git-state tasks (key clue lives in the dirty/staged/conflicted repo or the last failing test)",
        ),
        ("control", "Control tasks (everything is in the prompt/repo)"),
        (
            "hard-noisy",
            "Hard / noisy: key requirement mid-session, buried under long tool output",
        ),
        (
            "hard-bigdiff",
            "Hard / big diff: 1000+ line mostly-mechanical diff, small key change",
        ),
        (
            "hard-hidden-state",
            "Hard / hidden state: clue only in git stash, untracked files or a reverted attempt",
        ),
    ):
        rows = [
            (c, s["conditions"][c].get(label))
            for c in s["conditions"]
            if s["conditions"][c].get(label)
        ]
        if not rows:
            continue
        lines += [
            f"## {title}",
            "",
            "| condition | completed | rate | 95% CI | mean time (s) | mean steps | mean tool calls | mean tokens (total) | mean tokens (in+out) | timeouts |",
            "|---|---|---|---|---|---|---|---|---|---|",
        ]
        for c, v in rows:
            ci = f"{round(100 * v['ci95'][0])}-{round(100 * v['ci95'][1])}%"
            lines.append(
                f"| {c} | {v['completed']}/{v['n']} | {_pct(v['rate'])} | {ci} | {v['mean_duration_s']} | "
                f"{v['mean_steps']} | {v['mean_tool_calls']} | {v['mean_tokens_total']} | {v['mean_tokens_io']} | {v['timeouts']} |"
            )
        lines.append("")
    conds = list(s["conditions"])
    lines += [
        "## Per task (accepted runs / valid runs)",
        "",
        "| task | category | " + " | ".join(conds) + " |",
        "|---|---|" + "---|" * len(conds),
    ]
    for tid, row in s["tasks"].items():
        lines.append(
            f"| {tid} | {cats.get(tid, '?')} | " + " | ".join(row[c] for c in conds) + " |"
        )
    for d in doc.get("discarded", []):
        lines += [
            "",
            f"Discarded run (re-run afterwards): {d['task']} / {d['condition']} - {d.get('discarded_reason', '?')}",
        ]
    errs = {c: n for c, n in s["errors"].items() if n}
    if errs:
        lines += [
            "",
            "Runs excluded as infrastructure errors (no valid outcome): "
            + ", ".join(f"{c}: {n}" for c, n in errs.items()),
        ]
    text = "\n".join(lines) + "\n"
    if base is not None and doc.get("compare"):
        text += "\n" + compare_markdown(doc, base, **web)
    return text
