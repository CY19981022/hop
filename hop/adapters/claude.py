"""Claude Code adapter. OWNER: module B.

On-disk format: see docs/formats.md#claude-code
  ~/.claude/projects/<cwd with / -> ->/<sessionId>.jsonl   ($CLAUDE_CONFIG_DIR moves the root)
Fixtures: tests/fixtures/claude/   Tests: tests/test_adapter_claude.py

Read-only: session files are only ever opened for reading. Parsing lives in ``claude_parse`` and
tool analysis (files touched / test runs) in ``claude_extract``.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from pathlib import Path

from hop.adapters.base import BaseAdapter, SessionNotFound, home, register
from hop.adapters.claude_parse import Rec, clean_user_text, mtime_iso, parse_session, parse_ts
from hop.model import Session, SessionRef

_HEAD_BYTES = 128 * 1024
_TAIL_BYTES = 128 * 1024


def encode_cwd(cwd: str | Path) -> str:
    """Claude Code's project-directory slug for ``cwd`` (every non-alphanumeric char -> ``-``).

    Only used as a *fallback filter* when a file has no ``cwd`` field; slugs are never decoded.
    """
    return re.sub(r"[^A-Za-z0-9]", "-", str(cwd))


def _text(v: object) -> bool:
    return isinstance(v, str) and bool(v)


def _norm(p: str | Path) -> str:
    s = os.path.normpath(str(p))
    try:
        return os.path.realpath(s)
    except OSError:
        return s


@register
class ClaudeAdapter(BaseAdapter):
    name = "claude"
    display_name = "Claude Code"
    binary = "claude"
    implemented = True

    def default_root(self) -> Path:
        cfg = os.environ.get("CLAUDE_CONFIG_DIR")
        return (Path(cfg) if cfg else home() / ".claude") / "projects"

    # -- location ------------------------------------------------------------------------
    @property
    def projects_dir(self) -> Path:
        """``root`` may be the projects dir, a config dir (``.claude``) or a fake ``$HOME``."""
        root = self.root
        for sub in (("projects",), (".claude", "projects")):
            cand = root.joinpath(*sub)
            if cand.is_dir():
                return cand
        return root

    def _session_files(self) -> Iterator[Path]:
        """``<projects>/<slug>/<id>.jsonl`` only (subagent logs live one level deeper)."""
        base = self.projects_dir
        try:
            slugs = sorted(p for p in base.iterdir() if p.is_dir())
        except OSError:
            return
        for d in slugs:
            try:
                yield from sorted(f for f in d.iterdir() if f.suffix == ".jsonl" and f.is_file())
            except OSError:
                continue

    # -- Adapter API -----------------------------------------------------------------------
    def detect(self) -> bool:
        """True only if at least one session ``<slug>/<id>.jsonl`` exists (cheap: no parsing).

        A missing root, a completely empty directory, or a store that holds no session file
        (e.g. only empty project folders) is *not detected*.
        """
        return next(self._session_files(), None) is not None

    def list_sessions(self, cwd: Path | None = None) -> list[SessionRef]:
        want = _norm(cwd) if cwd is not None else None
        want_slug = encode_cwd(os.path.normpath(str(cwd))) if cwd is not None else None
        rows: list[tuple[bool, float, str, SessionRef]] = []
        for f in self._session_files():
            got = self._ref(f)
            if got is None:
                continue
            ref, sort_key, has_records = got
            if want is not None:
                if ref.cwd is not None:
                    if _norm(ref.cwd) != want:
                        continue
                elif not has_records or f.parent.name != want_slug:
                    # slug fallback is only for files that hold records but no ``cwd`` field;
                    # a file without any record cannot be attributed to a project reliably
                    continue
            rows.append((has_records, sort_key, ref.session_id, ref))
        # newest first; files without any record (empty/garbage) always go last so that
        # ``refs[0]`` (the "newest session" used by `hop pack`/`resume`) is never an empty file
        # while a real session exists
        rows.sort(key=lambda r: (r[0], r[1], r[2]), reverse=True)
        return [r[3] for r in rows]

    def load(self, session_id: str) -> Session:
        path = self._find(session_id)
        try:
            return parse_session(path, path.stem)
        except OSError as e:
            raise SessionNotFound(f"cannot read Claude Code session {session_id}: {e}") from e

    # -- internals -----------------------------------------------------------------------------
    def _find(self, session_id: str) -> Path:
        sid = session_id.strip()
        if not sid or "/" in sid or "\\" in sid or sid in (".", ".."):
            raise SessionNotFound(f"no Claude Code session {session_id!r}")
        files = list(self._session_files())
        exact = [f for f in files if f.stem == sid]
        cands = exact or [f for f in files if f.stem.startswith(sid)]
        if not cands:
            raise SessionNotFound(
                f"no Claude Code session {session_id!r} under {self.projects_dir}"
            )
        if not exact and len({f.stem for f in cands}) > 1:
            ids = ", ".join(sorted({f.stem for f in cands})[:5])
            raise SessionNotFound(f"session id prefix {session_id!r} is ambiguous: {ids}")
        return max(cands, key=lambda f: f.stat().st_mtime)

    def _ref(self, f: Path) -> tuple[SessionRef, float, bool] | None:
        """Cheap listing entry from the head and tail of the file (no full parse).

        Empty files are listed too (all fields ``None`` except id/path and an mtime-based time), but
        ``list_sessions`` puts files without any record after all files that have records.
        Returns ``(ref, sort_key, has_records)`` or ``None`` when the file cannot be read.
        ``updated_at`` is the timestamp of the last record in the file; when no record carries a
        readable timestamp it falls back to the file mtime (``SessionRef`` has no warnings field,
        so the fallback is only reported by ``load()`` in ``Session.warnings``).
        """
        try:
            st = f.stat()
            head = _read_chunk(f, 0, _HEAD_BYTES)
            tail = (
                head
                if st.st_size <= _HEAD_BYTES
                else _read_chunk(f, st.st_size - _TAIL_BYTES, None)
            )
        except OSError:
            return None
        head_recs = _records_of(head, drop_first=False)
        tail_recs = _records_of(tail, drop_first=st.st_size > _HEAD_BYTES)
        newest_first = [*reversed(tail_recs), *reversed(head_recs)]

        def field(key: str) -> str | None:
            return next(
                (r.d[key] for r in newest_first if isinstance(r.d.get(key), str) and r.d[key]), None
            )

        cwd = next((r.d["cwd"] for r in head_recs if _text(r.d.get("cwd"))), None) or field("cwd")
        title = None
        for r in newest_first:
            if r.type == "ai-title" and _text(r.d.get("aiTitle")):
                title = r.d["aiTitle"]
                break
            if r.type == "custom-title" and _text(r.d.get("customTitle")):
                title = r.d["customTitle"]
                break
        if title is None:
            title = _head_title(head_recs)
        stamped = [
            r.d["timestamp"] for r in newest_first if parse_ts(r.d.get("timestamp")) is not None
        ]
        if stamped:  # last record in file order that carries a readable timestamp
            updated: str | None = stamped[0]
            key = parse_ts(updated) or 0.0
        else:
            updated = mtime_iso(st.st_mtime)
            key = st.st_mtime
        model = next(
            (
                m
                for r in newest_first
                if r.type == "assistant"
                and (m := r.message.get("model"))
                and isinstance(m, str)
                and m != "<synthetic>"
            ),
            None,
        )
        ref = SessionRef(
            agent="claude",
            session_id=f.stem,
            cwd=cwd,
            updated_at=updated,
            title=title,
            path=str(f),
            git_branch=field("gitBranch"),
            model=model,
        )
        return ref, key, bool(head_recs or tail_recs)


def _read_chunk(path: Path, start: int, size: int | None) -> bytes:
    with path.open("rb") as fh:
        fh.seek(start)
        return fh.read(size) if size is not None else fh.read()


def _records_of(chunk: bytes, drop_first: bool) -> list[Rec]:
    """Records from a byte window; a window cut mid-line loses its first/last partial line."""
    import json

    lines = chunk.split(b"\n")
    if drop_first and lines:
        lines = lines[1:]
    out: list[Rec] = []
    for i, raw in enumerate(lines):
        try:
            obj = json.loads(raw.decode("utf-8", errors="replace"))
        except ValueError:
            continue
        if isinstance(obj, dict):
            out.append(Rec(i, obj))
    return out


def _head_title(recs: list[Rec]) -> str | None:
    for r in recs:
        if r.type != "user" or r.d.get("isMeta") or r.sidechain:
            continue
        c = r.message.get("content")
        if isinstance(c, str):
            role, text = clean_user_text(c)
            if role == "user" and text:
                return " ".join(text.split())[:80]
    return None


__all__ = ["ClaudeAdapter", "encode_cwd"]
