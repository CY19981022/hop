"""Find network use in OpenCode run logs (contamination audit). OWNER: module H.

The bwrap sandbox keeps the network (the hosted model needs it), so an agent can search the web for a task's
answer. This scans ``logs/*.log.jsonl`` for OpenCode web tools and for network commands run through ``bash``.
It only sees what the agent logged; treat a clean report as "no logged network use".
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from bench import logstore

WEB_TOOLS = {"websearch", "webfetch"}
NET_CMD = re.compile(
    r"\b(?:curl|wget|nc|ncat|aria2c)\b|https?://|\bgit\s+(?:clone|fetch|pull|ls-remote)\b"
    r"|\b(?:pip3?|uv\s+pip|npm|pnpm|yarn)\s+(?:install|add|download)\b|\burllib\b|\brequests\.get\b"
)


def is_network_call(tool: str, inp: Any) -> bool:
    cmd = inp.get("command", "") if isinstance(inp, dict) else ""
    return tool in WEB_TOOLS or (tool == "bash" and bool(NET_CMD.search(cmd)))


def web_calls(log: Path) -> list[dict[str, Any]]:
    """Network-related tool calls in one OpenCode JSON event log file."""
    return web_calls_text(Path(log).read_text(encoding="utf-8", errors="replace"))


def web_calls_text(text: str) -> list[dict[str, Any]]:
    """Network-related tool calls in OpenCode JSON event log text."""
    found = []
    for line in text.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        part = ev.get("part") if isinstance(ev, dict) else None
        if not isinstance(part, dict) or part.get("type") != "tool":
            continue
        tool = part.get("tool", "")
        state = part.get("state") or {}
        inp = state.get("input") or {}
        if is_network_call(tool, inp):
            out = str(state.get("output") or state.get("error") or "")
            found.append({"tool": tool, "input": inp, "output_head": out[:300]})
    return found


def run_logs(out_dir: Path) -> dict[str, str]:
    """``{run stem: log text}`` for ``logs/*.log.jsonl`` in a loose ``logs/`` dir or in ``logs.tar.gz``."""
    logs = {}
    for name, data in logstore.read_logs(out_dir).items():
        if name.endswith(".log.jsonl") and "/" not in name:
            logs[name.removesuffix(".log.jsonl")] = data.decode("utf-8", errors="replace")
    return dict(sorted(logs.items()))


def audit_dir(out_dir: Path) -> dict[str, list[dict[str, Any]]]:
    """``{run stem: [calls]}`` for every run log of a results dir (dir or archive) that touched the network."""
    res = {}
    for stem, text in run_logs(out_dir).items():
        calls = web_calls_text(text)
        if calls:
            res[stem] = calls
    return res


def render(report: dict[str, list[dict[str, Any]]], total_logs: int) -> str:
    lines = [f"{total_logs - len(report)}/{total_logs} run logs without network tool calls"]
    for stem, calls in report.items():
        lines.append(f"- {stem}: {len(calls)} call(s)")
        for c in calls:
            what = c["input"].get("query") or c["input"].get("url") or c["input"].get("command", "")
            lines.append(f"    {c['tool']}: {str(what)[:160]}")
    return "\n".join(lines)
