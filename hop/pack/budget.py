"""Size control for packs: token estimate and importance-ranked diff selection. OWNER: module E.

A handoff pack is read by an LLM, so its size is a budget, not a detail. Strategy:

* the *diff* is the biggest and least dense part, so it is selected per file: files the session
  edited first, ordinary source next, tests/docs after, generated noise (lock files, minified
  bundles, snapshots, vendored code) last; within a tier the smaller diffs first so that more
  files fit. Files that do not fit are dropped whole (they stay listed in ``diff_stat`` and
  ``status``); one file may be cut at a line boundary to use the remaining space.
* everything else (messages, commit list, test output) is clipped by the builder.
"""

from __future__ import annotations

import fnmatch
import math
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import PurePosixPath

from hop.pack.sensitive import diff_paths, split_diff

CHARS_PER_TOKEN = 3.5
TRUNC_MARK = "[... hop: diff for this file truncated ...]\n"

_NOISE_NAMES = (
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "poetry.lock",
    "uv.lock",
    "Pipfile.lock",
    "Cargo.lock",
    "go.sum",
    "composer.lock",
    "Gemfile.lock",
    "*.lock",
    "*.min.js",
    "*.min.css",
    "*.map",
    "*.snap",
    "*.svg",
)
_NOISE_DIRS = {"node_modules", "vendor", "dist", "build", "__pycache__", "site-packages", ".venv"}
_LOWER_TIER_DIRS = {"docs", "doc", "tests", "test", "__tests__", "spec"}


def estimate_tokens(text: str) -> int:
    """Cheap, dependency-free token estimate (ASCII ~3.5 chars/token, other chars ~1 token)."""
    if not text:
        return 0
    non_ascii = sum(1 for c in text if ord(c) > 127)
    return math.ceil((len(text) - non_ascii) / CHARS_PER_TOKEN + non_ascii)


def bytes_for_tokens(tokens: int) -> int:
    return max(0, int(tokens * CHARS_PER_TOKEN))


def _tier(path: str, priority: set[str], binary: bool) -> int:
    """Lower is more important."""
    p = PurePosixPath(path)
    if binary or any(fnmatch.fnmatchcase(p.name, pat) for pat in _NOISE_NAMES):
        return 3
    if any(part in _NOISE_DIRS for part in p.parts[:-1]):
        return 3
    if path in priority:
        return 0
    if any(part in _LOWER_TIER_DIRS for part in p.parts[:-1]) or p.suffix in {
        ".md",
        ".rst",
        ".txt",
    }:
        return 2
    return 1


@dataclass
class DiffSelection:
    diff: str
    truncated: bool
    omitted: list[str]  # paths dropped entirely
    cut: list[str]  # paths included only partially


def select_diff(diff: str, max_bytes: int, priority: Iterable[str] = ()) -> DiffSelection:
    """Fit ``diff`` into ``max_bytes`` (UTF-8) keeping the most important files first."""
    raw = diff.encode("utf-8", "replace")
    if len(raw) <= max_bytes:
        return DiffSelection(diff, False, [], [])
    prio = set(priority)
    items = []
    for idx, (header, chunk) in enumerate(split_diff(diff)):
        paths = diff_paths(header)
        path = paths[-1] if paths else ""
        binary = "\nBinary files " in chunk or "\nGIT binary patch" in chunk
        size = len(chunk.encode("utf-8", "replace"))
        items.append((_tier(path, prio, binary), size, idx, path, chunk))
    items.sort(key=lambda t: (t[0], t[1], t[2]))
    kept: list[tuple[int, str]] = []
    omitted: list[str] = []
    cut: list[str] = []
    used = 0
    for _, size, idx, path, chunk in items:
        if used + size <= max_bytes:
            kept.append((idx, chunk))
            used += size
            continue
        room = max_bytes - used - len(TRUNC_MARK)
        # Cut only when it keeps something useful (a header + a few lines).
        if room >= 300 and not cut:
            part = chunk.encode("utf-8", "replace")[:room].decode("utf-8", "ignore")
            part = part[: part.rfind("\n") + 1] if "\n" in part else part
            kept.append((idx, part + TRUNC_MARK))
            used += len((part + TRUNC_MARK).encode("utf-8", "replace"))
            cut.append(path)
        else:
            omitted.append(path)
    kept.sort(key=lambda t: t[0])  # restore git's order for readability
    out = "".join(c for _, c in kept)
    if len(out.encode("utf-8", "replace")) > max_bytes:  # last resort (single huge line)
        out = out.encode("utf-8", "replace")[:max_bytes].decode("utf-8", "ignore")
    return DiffSelection(out, True, omitted, cut)
