"""Codex CLI adapter. OWNER: module C.

On-disk format: see docs/formats.md#codex-cli
  ~/.codex/sessions/YYYY/MM/DD/rollout-<ts>-<uuid>.jsonl   ($CODEX_HOME moves the root)
Fixtures: tests/fixtures/codex/   Tests: tests/test_adapter_codex.py

Read-only.  ``root`` may be the ``sessions`` directory itself (what ``default_root()`` returns),
a ``$CODEX_HOME`` (``.codex``) directory, or a fake ``$HOME`` containing ``.codex`` - tests pass
any of these.  ``archived_sessions`` next to ``sessions`` is searched by ``load`` only, so
``list_sessions`` shows what the user sees in ``codex resume``.  Parsing lives in
``codex_parse.py``; tool/command helpers in ``codex_tools.py``.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from hop.adapters.base import BaseAdapter, SessionNotFound, home, register
from hop.adapters.codex_parse import (
    AGENT,
    iso_z,
    mtime_iso,
    parse_rollout,
    parse_ts,
    strip_injected,
)
from hop.model import Session, SessionRef

_UUID = re.compile(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})")
_HEAD_BYTES = 128 * 1024
_TAIL_BYTES = 64 * 1024


def _file_id(path: Path) -> str | None:
    """Thread uuid from ``rollout-<ts>-<uuid>.jsonl`` (last uuid in the name)."""
    found = _UUID.findall(path.name)
    return found[-1] if found else None


def _same_dir(a: str, b: Path) -> bool:
    na, nb = os.path.normpath(a), os.path.normpath(str(b))
    if na == nb:
        return True
    try:
        return os.path.realpath(na) == os.path.realpath(nb)
    except OSError:
        return False


def _reverse_lines(fh: Any, end: int, chunk: int, start: int = 0) -> Iterator[tuple[int, bytes]]:
    """Yield ``(line_start_offset, line_bytes)`` newest first for the lines that begin in ``[start, end)``.

    Reads backwards in ``chunk``-sized blocks. ``pending`` holds the bytes that follow the current
    block up to the next newline, i.e. the head of a line that starts inside (or before) the block.
    It is emitted at the end only when a line actually starts at ``start``.
    """
    pos = end
    pending = b""
    at_eof = True
    while pos > start:
        n = min(chunk, pos - start)
        pos -= n
        fh.seek(pos)
        block = fh.read(n)
        if at_eof and not pending and block.endswith(b"\n"):
            block = block[:-1]  # a final newline terminates the last line, it starts no empty line
        at_eof = False
        cut = block.rfind(b"\n")
        if cut < 0:
            pending = block + pending  # block has no newline: it is part of the pending line
            continue
        tail = block[cut + 1 :] + pending  # completes the line that starts right after ``cut``
        head = block[:cut]  # ends right before ``cut``; its own start is earlier
        pieces = head.split(b"\n")  # pieces[0] is a partial line (unless pos == 0)
        # lines fully inside this block: pieces[1:] ; plus ``tail``
        base = pos
        offs: list[tuple[int, bytes]] = []
        off = base
        for piece in pieces:
            offs.append((off, piece))
            off += len(piece) + 1
        inner = offs[1:]  # each of these starts right after a newline inside the block
        inner.append((pos + cut + 1, tail))
        yield from reversed(inner)
        pending = pieces[0]
    if start == 0:
        yield 0, pending
    elif pos == start and start < end:
        fh.seek(start - 1)
        if fh.read(1) == b"\n":  # a line begins exactly at ``start``
            yield start, pending


def _json_obj(line: bytes) -> dict[str, Any] | None:
    try:
        rec = json.loads(line)
    except ValueError:
        return None
    return rec if isinstance(rec, dict) else None


def _record_ts(rec: dict[str, Any]) -> str | None:
    """RFC 3339 timestamp of a record (epoch numbers converted), else None."""
    value = rec.get("timestamp")
    if isinstance(value, str):
        return value if parse_ts(value) else None
    dt = parse_ts(value)
    return iso_z(dt) if dt else None


class _HeadInfo:
    """What a cheap listing needs; ``latest_*`` come from resumed segments seen in the tail."""

    def __init__(self) -> None:
        self.cwd: str | None = None
        self.meta_id: str | None = None
        self.title: str | None = None
        self.branch: str | None = None
        self.model: str | None = None
        self.latest_branch: str | None = None
        self.latest_model: str | None = None
        self.metas = 0

    @property
    def done(self) -> bool:
        return bool(self.cwd and self.title and self.branch and self.model)


def _str(v: Any) -> str | None:
    return v if isinstance(v, str) and v else None


def _scan_line(info: _HeadInfo, line: bytes, latest_only: bool = False) -> None:
    if not line.strip():
        return
    try:
        rec = json.loads(line)
    except ValueError:
        return
    if not isinstance(rec, dict):
        return
    payload = rec.get("payload") if isinstance(rec.get("payload"), dict) else rec
    typ = rec.get("type")
    if typ == "session_meta" or (typ is None and "id" in rec and "timestamp" in rec):
        info.metas += 1
        git = payload.get("git") if isinstance(payload.get("git"), dict) else {}
        branch = _str(git.get("branch"))
        if latest_only:
            # tail is scanned newest-first: keep the first (= newest) branch we meet
            if branch and info.latest_branch is None:
                info.latest_branch = branch
        elif info.metas > 1:
            if branch:
                info.latest_branch = branch  # forward scan: later segment wins, like load()
        else:
            if info.cwd is None:
                info.cwd = _str(payload.get("cwd"))
            if info.meta_id is None:
                info.meta_id = _str(payload.get("id"))
            if branch and info.branch is None:
                info.branch = branch
            if info.model is None:
                info.model = _str(payload.get("model"))
    elif typ == "turn_context":
        model = _str(payload.get("model"))
        if model:
            if info.model is None:
                info.model = model
            if latest_only:
                if info.latest_model is None:  # newest-first: first one met is the latest
                    info.latest_model = model
            else:
                info.latest_model = model  # forward: later turn_context wins, like load()
    elif (
        not latest_only
        and info.title is None
        and typ == "event_msg"
        and payload.get("type") == "user_message"
        and isinstance(payload.get("message"), str)
    ):
        clean = strip_injected(payload["message"])
        first = next((ln.strip() for ln in clean.splitlines() if ln.strip()), "")
        info.title = first[:80] or None


@register
class CodexAdapter(BaseAdapter):
    name = "codex"
    display_name = "Codex CLI"
    binary = "codex"
    implemented = True

    def default_root(self) -> Path:
        cfg = os.environ.get("CODEX_HOME")
        return (Path(cfg) if cfg else home() / ".codex") / "sessions"

    # -- discovery -----------------------------------------------------------------------
    def _dirs(self, archived: bool = False) -> list[Path]:
        root = self.root
        if root.name == "sessions":
            live, arch = root, root.parent / "archived_sessions"
        elif (root / "sessions").is_dir():
            live, arch = root / "sessions", root / "archived_sessions"
        elif (root / ".codex" / "sessions").is_dir():
            live, arch = root / ".codex" / "sessions", root / ".codex" / "archived_sessions"
        else:
            live, arch = root, root / "archived_sessions"
        dirs = [live] + ([arch] if archived else [])
        return [d for d in dirs if d.is_dir()]

    def _rollouts(self, archived: bool = False) -> Iterator[Path]:
        for d in self._dirs(archived):
            yield from sorted(d.rglob("rollout-*.jsonl"))

    # -- cheap listing -------------------------------------------------------------------
    def list_sessions(self, cwd: Path | None = None) -> list[SessionRef]:
        refs: list[tuple[float, str, SessionRef]] = []
        for path in self._rollouts():
            ref = self._ref(path)
            if ref is None:
                continue
            if cwd is not None and not (ref.cwd and _same_dir(ref.cwd, Path(cwd))):
                continue
            dt = parse_ts(ref.updated_at)
            refs.append((dt.timestamp() if dt else 0.0, path.name, ref))
        refs.sort(key=lambda t: (t[0], t[1]), reverse=True)
        return [r for _, _, r in refs]

    def _ref(self, path: Path) -> SessionRef | None:
        """Listing entry from a bounded head scan + a backward tail scan.

        The tail scan walks backwards block by block until it meets the head region (or the
        newest branch/model are both known), so lines longer than one block are handled.
        """
        sid = _file_id(path)
        try:
            size = path.stat().st_size
            with path.open("rb") as fh:
                head = fh.read(_HEAD_BYTES)
                info = _HeadInfo()
                if size <= _HEAD_BYTES:  # small file: one forward pass sees every record
                    for line in head.split(b"\n"):
                        _scan_line(info, line)
                else:
                    head_lines = head.split(b"\n")
                    head_end = len(head) - len(head_lines[-1])  # start of the cut last line
                    for line in head_lines[:-1]:
                        _scan_line(info, line)
                    tail_info = _HeadInfo()  # separate: only the newest segment in the tail counts
                    for _, line in _reverse_lines(fh, size, _TAIL_BYTES, head_end):
                        if b'"turn_context"' not in line and b'"session_meta"' not in line:
                            continue
                        _scan_line(tail_info, line, latest_only=True)
                        if tail_info.latest_model and tail_info.latest_branch:
                            break
                    info.latest_model = tail_info.latest_model or info.latest_model
                    info.latest_branch = tail_info.latest_branch or info.latest_branch
                updated = self._last_timestamp(fh, size)
        except OSError:
            return None
        if sid is None:
            sid = info.meta_id
        if sid is None:
            return None
        return SessionRef(
            agent=AGENT,
            session_id=sid,
            cwd=info.cwd,
            updated_at=updated,
            title=info.title,
            path=str(path),
            git_branch=info.latest_branch or info.branch,
            model=info.latest_model or info.model,
        )

    @staticmethod
    def _last_timestamp(fh: Any, size: int) -> str | None:
        """Timestamp of the last record that has one, scanning backwards from the end of the file
        (block by block, stitching lines cut by block boundaries). Falls back to the file mtime."""
        for _, line in _reverse_lines(fh, size, _TAIL_BYTES):
            if not line.strip():
                continue
            rec = _json_obj(line)
            if rec is not None and (ts := _record_ts(rec)):
                return ts
        try:
            return mtime_iso(Path(fh.name))
        except (OSError, TypeError):
            return None

    # -- full load -----------------------------------------------------------------------
    def load(self, session_id: str) -> Session:
        sid = session_id.strip()
        if not sid:
            raise SessionNotFound("empty Codex session id")
        paths = [p for p in self._rollouts(archived=True) if self._matches(p, sid)]
        exact = [p for p in paths if (_file_id(p) or "").lower() == sid.lower() or p.stem == sid]
        paths = exact or paths
        if not paths:
            zst = [
                p
                for d in self._dirs(archived=True)
                for p in d.rglob("rollout-*.jsonl.zst")
                if sid.lower() in p.name.lower()
            ]
            if zst:
                s = Session(agent=AGENT, session_id=sid, source_path=str(zst[0]))
                s.updated_at = mtime_iso(zst[0])
                s.warnings.append("compressed rollout (.jsonl.zst) is not supported; skipped")
                return s
            raise SessionNotFound(f"no Codex session matching {session_id!r} under {self.root}")
        if len(paths) > 1:
            ids = ", ".join(sorted({_file_id(p) or p.stem for p in paths})[:5])
            raise SessionNotFound(f"ambiguous Codex session id {session_id!r}: {ids}")
        path = paths[0]
        return parse_rollout(path, _file_id(path) or sid)

    @staticmethod
    def _matches(path: Path, sid: str) -> bool:
        fid = _file_id(path)
        s = sid.lower()
        if fid and (fid.lower() == s or (len(s) >= 4 and fid.lower().startswith(s))):
            return True
        return path.stem == sid or path.name == sid
