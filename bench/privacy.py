"""Scrub machine-specific absolute paths before anything is written to ``bench/results``. OWNER: module H.

The agent may print real paths of the box it runs on (``/home/<user>/...``); results are meant to be
committed and shared, so home directories are collapsed to ``~``. Web tools can also pull e-mail
addresses of third parties (paper authors, maintainers) into the logs; those become ``[email]``.
The *output* of web tools and network commands is dropped from run logs altogether (the call itself - query, URL,
command - is kept for the contamination audit): fetched pages can hold personal data of real people.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from bench import logstore
from bench.audit import is_network_call

_HOME = re.compile(r"(?:/home|/Users)/[^/\s\"'\\:;,)\]}>=]+|/root(?![\w.-])")
# The local part starts with an alphanumeric that does not follow a backslash, so JSON-escaped
# "\\n@pytest.mark.parametrize" and diff lines "+@decorator" are not taken for addresses. A local
# part already replaced by an earlier, older scrub ("[email]@host") is caught too.
EMAIL = re.compile(
    r"(?:\[email\]|(?<![\\.%+-])[A-Za-z0-9][A-Za-z0-9._%+-]*)@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"
)
EMAIL_PLACEHOLDER = "[email]"
_TEXT_SUFFIXES = {".json", ".jsonl", ".md", ".txt", ".diff"}


def scrub(text: str) -> str:
    """Replace ``/home/<user>``, ``/Users/<user>`` and ``/root`` with ``~`` and e-mail addresses with ``[email]``."""
    text = _HOME.sub("~", text)
    while True:  # glued addresses ("a@b.dea@b.de") leave "[email]@b.de" after one pass
        new = EMAIL.sub(EMAIL_PLACEHOLDER, text)
        if new == text:
            return text
        text = new


WEB_OUTPUT_PLACEHOLDER = "[web/network output removed by bench.privacy]"
# web content re-printed by a later local command (e.g. the agent dumping OpenCode's own session DB)
_WEB_MARKERS = re.compile(
    r'search_id(?:\\)*"|Skip to content|<!DOCTYPE html|<html[\s>]', re.IGNORECASE
)


def strip_web_outputs(jsonl: str) -> str:
    """Blank the output of web tools / network commands in an OpenCode JSON event log; other lines untouched."""
    out = []
    for line in jsonl.split("\n"):
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            out.append(line)
            continue
        part = ev.get("part") if isinstance(ev, dict) else None
        state = part.get("state") if isinstance(part, dict) else None
        if (
            isinstance(state, dict)
            and part.get("type") == "tool"
            and (
                is_network_call(part.get("tool", ""), state.get("input") or {})
                or _WEB_MARKERS.search(str(state.get("output") or ""))
            )
            and any(
                state.get(k) not in (None, WEB_OUTPUT_PLACEHOLDER)
                for k in ("output", "error", "metadata")
            )
        ):
            for k in ("output", "error"):
                if state.get(k) is not None:
                    state[k] = WEB_OUTPUT_PLACEHOLDER
            if "metadata" in state:
                state["metadata"] = {}
            line = json.dumps(ev, ensure_ascii=False)
        out.append(line)
    return "\n".join(out)


def scrub_log(jsonl: str) -> str:
    """``scrub`` for agent event logs: drop web outputs, then collapse paths and e-mail addresses."""
    return scrub(strip_web_outputs(jsonl))


def scrub_bytes(name: str, data: bytes) -> bytes:
    """Scrub one result file by name (run logs get ``scrub_log``); non-text / undecodable files unchanged."""
    if Path(name).suffix not in _TEXT_SUFFIXES:
        return data
    try:
        old = data.decode("utf-8")
    except UnicodeDecodeError:
        return data
    new = scrub_log(old) if name.endswith(".log.jsonl") else scrub(old)
    return new.encode("utf-8") if new != old else data


def scrub_tree(root: Path) -> int:
    """Rewrite every text result file under ``root`` (and inside ``logs.tar.gz``) in place; returns how many
    files changed (an archive counts once)."""
    changed = 0
    for f in Path(root).rglob("*"):
        if f.is_file() and f.suffix in _TEXT_SUFFIXES:
            old = f.read_text(encoding="utf-8")
            new = scrub_log(old) if f.name.endswith(".log.jsonl") else scrub(old)
            if new != old:
                f.write_text(new, encoding="utf-8")
                changed += 1
        for arc in sorted(Path(root).rglob(logstore.ARCHIVE)):
            members = logstore.read_logs(arc.parent)
            new = {n: scrub_bytes(n, d) for n, d in members.items()}
            if new != members:
                logstore.write_archive(arc.parent, new)
                changed += 1
    return changed
