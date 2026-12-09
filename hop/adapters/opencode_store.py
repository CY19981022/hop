"""OpenCode on-disk readers (SQLite + legacy JSON tree). OWNER: module D.

Both backends are reduced to the same plain records (``RawSession`` / ``RawMessage``) so that the
adapter's conversion code does not care where the data came from.  Everything here is **read-only**:
SQLite is opened with ``mode=ro`` + ``PRAGMA query_only=1`` (falling back to ``immutable=1`` when a
WAL cannot be opened read-only), and only the ``session`` / ``message`` / ``part`` tables are
queried - never ``account`` / ``credential`` or the other tables.  Nothing in this module raises on
bad data: problems are returned as warnings or yield empty results.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

_SESSION_COLS = (
    "id",
    "project_id",
    "parent_id",
    "directory",
    "title",
    "version",
    "time_created",
    "time_updated",
    "model",
)


@dataclass
class RawMessage:
    id: str
    created: int | None
    data: dict[str, Any]
    parts: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class RawSession:
    id: str
    directory: str | None = None
    title: str | None = None
    version: str | None = None
    parent_id: str | None = None
    project_id: str | None = None
    created: int | None = None
    updated: int | None = None
    model: str | None = None  # model id from the session row, when present
    source: str = ""  # db / json file the session came from


def _int(v: Any) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _json_obj(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, (str, bytes)):
        try:
            obj = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            return None
        return obj if isinstance(obj, dict) else None
    return None


def _model_id(raw: Any) -> str | None:
    obj = _json_obj(raw)
    if obj:
        mid = obj.get("id") or obj.get("modelID")
        return mid if isinstance(mid, str) else None
    return raw if isinstance(raw, str) and raw and not raw.startswith("{") else None


# --------------------------------------------------------------------------- SQLite


@contextmanager
def open_ro(path: Path) -> Iterator[sqlite3.Connection | None]:
    """Read-only connection (or ``None`` if the file cannot be opened as SQLite)."""
    con: sqlite3.Connection | None = None
    for extra in ("", "&immutable=1"):
        try:
            con = sqlite3.connect(f"file:{quote(str(path))}?mode=ro{extra}", uri=True, timeout=2.0)
            con.execute("PRAGMA query_only=1")
            con.execute("SELECT count(*) FROM sqlite_master").fetchone()
            break
        except sqlite3.Error:
            if con is not None:
                with suppress(sqlite3.Error):
                    con.close()
            con = None
    try:
        yield con
    finally:
        if con is not None:
            with suppress(sqlite3.Error):
                con.close()


def _columns(con: sqlite3.Connection, table: str) -> set[str]:
    try:
        return {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
    except sqlite3.Error:
        return set()


def _row_to_session(row: dict[str, Any], source: str) -> RawSession | None:
    sid = row.get("id")
    if not isinstance(sid, str) or not sid:
        return None
    return RawSession(
        id=sid,
        directory=row.get("directory") if isinstance(row.get("directory"), str) else None,
        title=row.get("title") if isinstance(row.get("title"), str) else None,
        version=row.get("version") if isinstance(row.get("version"), str) else None,
        parent_id=row.get("parent_id") if isinstance(row.get("parent_id"), str) else None,
        project_id=row.get("project_id") if isinstance(row.get("project_id"), str) else None,
        created=_int(row.get("time_created")),
        updated=_int(row.get("time_updated")),
        model=_model_id(row.get("model")),
        source=source,
    )


def db_sessions(path: Path) -> list[RawSession]:
    """All session rows of one ``opencode*.db`` (empty on any error)."""
    with open_ro(path) as con:
        if con is None:
            return []
        cols = _columns(con, "session")
        if not {"id", "directory"} <= cols:
            return []
        sel = ", ".join(c for c in _SESSION_COLS if c in cols)
        try:
            rows = con.execute(f"SELECT {sel} FROM session").fetchall()
        except sqlite3.Error:
            return []
        names = [c for c in _SESSION_COLS if c in cols]
        out = []
        for r in rows:
            s = _row_to_session(dict(zip(names, r, strict=True)), str(path))
            if s:
                out.append(s)
        return out


def db_load(path: Path, session_id: str) -> tuple[list[RawMessage], list[str]]:
    """Messages (with parts) of one session from the SQLite store."""
    warnings: list[str] = []
    with open_ro(path) as con:
        if con is None:
            return [], [f"{path.name}: cannot open database read-only"]
        try:
            mrows = con.execute(
                "SELECT id, time_created, data FROM message WHERE session_id = ? "
                "ORDER BY time_created, id",
                (session_id,),
            ).fetchall()
            prows = con.execute(
                "SELECT id, message_id, data FROM part WHERE session_id = ? "
                "ORDER BY time_created, id",
                (session_id,),
            ).fetchall()
        except sqlite3.Error as exc:
            return [], [f"{path.name}: query failed ({exc.__class__.__name__}: {exc})"]
    parts: dict[str, list[dict[str, Any]]] = {}
    for pid, mid, raw in prows:
        data = _json_obj(raw)
        if data is None:
            warnings.append(f"part {pid}: unparsable JSON skipped")
            continue
        data.setdefault("id", pid)
        parts.setdefault(mid, []).append(data)
    msgs: list[RawMessage] = []
    for mid, created, raw in mrows:
        data = _json_obj(raw)
        if data is None:
            warnings.append(f"message {mid}: unparsable JSON skipped")
            continue
        msgs.append(RawMessage(mid, _int(created), data, parts.get(mid, [])))
    return msgs, warnings


# --------------------------------------------------------------------------- legacy JSON tree


def _read_json(p: Path) -> dict[str, Any] | None:
    try:
        return _json_obj(p.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None


def legacy_session_files(storage: Path) -> list[Path]:
    """``storage/session/<projectID>/ses_*.json`` (also the oldest ``session/info/ses_*.json``)."""
    try:
        return sorted(storage.glob("session/*/ses_*.json"))
    except OSError:
        return []


def has_legacy_sessions(storage: Path) -> bool:
    return bool(legacy_session_files(storage))


def legacy_sessions(storage: Path) -> list[RawSession]:
    out: list[RawSession] = []
    for f in legacy_session_files(storage):
        d = _read_json(f)
        if not d:
            continue
        sid = d.get("id") if isinstance(d.get("id"), str) else f.stem
        t = d.get("time") if isinstance(d.get("time"), dict) else {}
        out.append(
            RawSession(
                id=sid,
                directory=d.get("directory") if isinstance(d.get("directory"), str) else None,
                title=d.get("title") if isinstance(d.get("title"), str) else None,
                version=d.get("version") if isinstance(d.get("version"), str) else None,
                parent_id=d.get("parentID") if isinstance(d.get("parentID"), str) else None,
                project_id=d.get("projectID") if isinstance(d.get("projectID"), str) else None,
                created=_int(t.get("created")),
                updated=_int(t.get("updated")),
                source=str(f),
            )
        )
    return out


def legacy_load(storage: Path, session_id: str) -> tuple[list[RawMessage], list[str]]:
    warnings: list[str] = []
    files: list[Path] = []
    for d in (storage / "message" / session_id, storage / "session" / "message" / session_id):
        with suppress(OSError):
            files += sorted(d.glob("*.json"))
    msgs: list[RawMessage] = []
    for f in files:
        data = _read_json(f)
        if data is None:
            warnings.append(f"{f.name}: unparsable JSON skipped")
            continue
        mid = data.get("id") if isinstance(data.get("id"), str) else f.stem
        t = data.get("time") if isinstance(data.get("time"), dict) else {}
        parts: list[dict[str, Any]] = []
        inline = data.get("parts")
        if isinstance(inline, list):  # oldest layout: parts embedded in the message
            parts = [p for p in inline if isinstance(p, dict)]
        else:
            pdir = storage / "part" / mid
            try:
                pfiles = sorted(pdir.glob("*.json"))
            except OSError:
                pfiles = []
            for pf in pfiles:
                pd = _read_json(pf)
                if pd is None:
                    warnings.append(f"{pf.name}: unparsable JSON skipped")
                else:
                    parts.append(pd)
        msgs.append(RawMessage(mid, _int(t.get("created")), data, parts))
    msgs.sort(key=lambda m: (m.created if m.created is not None else 0, m.id))
    return msgs, warnings
