"""Build a minimal ``opencode.db`` (SQLite) from the legacy JSON tree in ./home/.../storage.

The real database is Drizzle-managed (see docs/formats.md#opencode); this keeps only the columns
Hop reads: project(id, worktree), session(id, project_id, parent_id, directory, title, version,
time_created, time_updated), message(id, session_id, time_created, data) and
part(id, message_id, session_id, time_created, data). ``data`` is the legacy per-file JSON minus
its ``id`` / ``sessionID`` / ``messageID`` keys, exactly as opencode stores it.

Usage: python tests/fixtures/opencode/build_db.py <out-dir>   (writes <out-dir>/opencode.db)
Tests call ``build_db(tmp_path)`` so no binary file is committed.
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
STORAGE = HERE / "home" / ".local" / "share" / "opencode" / "storage"

SCHEMA = """
CREATE TABLE project (id TEXT PRIMARY KEY, worktree TEXT NOT NULL, vcs TEXT, time_created INTEGER, time_updated INTEGER);
CREATE TABLE session (id TEXT PRIMARY KEY, project_id TEXT NOT NULL, parent_id TEXT, slug TEXT, directory TEXT NOT NULL,
                      title TEXT NOT NULL, version TEXT NOT NULL, time_created INTEGER, time_updated INTEGER);
CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT NOT NULL, time_created INTEGER, time_updated INTEGER, data TEXT NOT NULL);
CREATE TABLE part (id TEXT PRIMARY KEY, message_id TEXT NOT NULL, session_id TEXT NOT NULL, time_created INTEGER, time_updated INTEGER, data TEXT NOT NULL);
"""


def _load(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8"))


def build_db(out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    db = out_dir / "opencode.db"
    if db.exists():
        db.unlink()
    con = sqlite3.connect(db)
    con.executescript(SCHEMA)
    for f in (STORAGE / "project").glob("*.json"):
        d = _load(f)
        con.execute("INSERT INTO project VALUES (?,?,?,?,?)", (d["id"], d["worktree"], d.get("vcs"), d["time"]["created"], d["time"]["updated"]))
    for f in (STORAGE / "session").glob("*/*.json"):
        d = _load(f)
        con.execute(
            "INSERT INTO session VALUES (?,?,?,?,?,?,?,?,?)",
            (d["id"], d["projectID"], d.get("parentID"), None, d["directory"], d["title"], d["version"], d["time"]["created"], d["time"]["updated"]),
        )
    for f in sorted((STORAGE / "message").glob("*/*.json")):
        d = _load(f)
        data = {k: v for k, v in d.items() if k not in ("id", "sessionID")}
        con.execute("INSERT INTO message VALUES (?,?,?,?,?)", (d["id"], d["sessionID"], d["time"]["created"], d["time"]["created"], json.dumps(data)))
    for n, f in enumerate(sorted((STORAGE / "part").glob("*/*.json"))):
        d = _load(f)
        data = {k: v for k, v in d.items() if k not in ("id", "sessionID", "messageID")}
        con.execute("INSERT INTO part VALUES (?,?,?,?,?,?)", (d["id"], d["messageID"], d["sessionID"], 1796000062000 + n, 1796000062000 + n, json.dumps(data)))
    con.commit()
    con.close()
    return db


if __name__ == "__main__":
    print(build_db(Path(sys.argv[1] if len(sys.argv) > 1 else ".")))
