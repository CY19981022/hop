"""Per-run logs of a results directory, stored either as ``logs/`` or as a reproducible ``logs.tar.gz``.

OWNER: module H. The archive is written with sorted member names, mtime 0 and uid/gid/uname/gname 0/"" so the
same logs always give byte-identical archives. Readers use ``tarfile`` directly (nothing is extracted into the
repository); a loose ``logs/`` directory, if present, takes precedence over the archive.
"""

from __future__ import annotations

import gzip
import io
import shutil
import tarfile
from pathlib import Path

LOG_DIR = "logs"
ARCHIVE = "logs.tar.gz"


def archive_path(out_dir: Path) -> Path:
    return Path(out_dir) / ARCHIVE


def has_logs(out_dir: Path) -> bool:
    out_dir = Path(out_dir)
    return (out_dir / LOG_DIR).is_dir() or archive_path(out_dir).is_file()


def read_logs(out_dir: Path) -> dict[str, bytes]:
    """``{member name relative to logs/: bytes}`` for one results directory."""
    out_dir = Path(out_dir)
    loose = out_dir / LOG_DIR
    if loose.is_dir():
        return {
            p.relative_to(loose).as_posix(): p.read_bytes()
            for p in sorted(loose.rglob("*"))
            if p.is_file()
        }
    arc = archive_path(out_dir)
    if not arc.is_file():
        return {}
    members: dict[str, bytes] = {}
    with tarfile.open(arc, "r:gz") as tar:
        for m in tar.getmembers():
            name = m.name[2:] if m.name.startswith("./") else m.name
            if not m.isfile() or name.startswith("/") or ".." in Path(name).parts:
                continue  # never follow odd members
            fh = tar.extractfile(m)
            if fh is not None:
                members[name] = fh.read()
    return dict(sorted(members.items()))


def pack_bytes(members: dict[str, bytes]) -> bytes:
    """Deterministic ``logs.tar.gz`` bytes for ``members`` (gzip header mtime is 0 too)."""
    tar_buf = io.BytesIO()
    with tarfile.open(fileobj=tar_buf, mode="w", format=tarfile.GNU_FORMAT) as tar:
        for name in sorted(members):
            data = members[name]
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mtime = 0
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            info.mode = 0o644
            tar.addfile(info, io.BytesIO(data))
    gz = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=gz, mtime=0, compresslevel=9) as g:
        g.write(tar_buf.getvalue())
    return gz.getvalue()


def write_archive(out_dir: Path, members: dict[str, bytes]) -> None:
    archive_path(out_dir).write_bytes(pack_bytes(members))


def pack_logs(out_dir: Path, *, remove: bool = True) -> Path | None:
    """Merge ``out_dir/logs/`` into ``out_dir/logs.tar.gz`` (archive content replaced by the loose files of the
    same name, other archive members kept) and delete ``logs/`` if ``remove``."""
    out_dir = Path(out_dir)
    loose = out_dir / LOG_DIR
    if not loose.is_dir():
        return archive_path(out_dir) if archive_path(out_dir).is_file() else None
    members: dict[str, bytes] = {}
    arc = archive_path(out_dir)
    if arc.is_file():  # keep archive members the loose dir does not replace
        with tarfile.open(arc, "r:gz") as tar:
            for m in tar.getmembers():
                name = m.name[2:] if m.name.startswith("./") else m.name
                if m.isfile() and not name.startswith("/") and ".." not in Path(name).parts:
                    fh = tar.extractfile(m)
                    if fh is not None:
                        members[name] = fh.read()
    members.update(
        {
            p.relative_to(loose).as_posix(): p.read_bytes()
            for p in sorted(loose.rglob("*"))
            if p.is_file()
        }
    )
    write_archive(out_dir, members)
    if remove:
        shutil.rmtree(loose)
    return archive_path(out_dir)


def extract_logs(out_dir: Path, dest: Path | None = None) -> int:
    """Write the logs of ``out_dir`` into ``dest`` (default ``out_dir/logs``); returns the file count."""
    members = read_logs(out_dir)
    dest = Path(dest) if dest is not None else Path(out_dir) / LOG_DIR
    for name, data in members.items():
        p = dest / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    return len(members)
