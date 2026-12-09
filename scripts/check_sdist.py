#!/usr/bin/env python3
"""Check that the source distribution is self-contained. OWNER: module A.

Builds the sdist, unpacks it into a temporary directory and runs the test suite there
(``pytest -o addopts=""``). Exit code 0 only if the build, the unpacking and every test succeed.

Offline-friendly: the build backend is not isolated, so ``build``/``hatchling`` must already be
installed in the interpreter running this script (``pip install build hatchling``).
``python -m build`` is preferred; if ``build`` is missing, hatchling's PEP 517 hook is used directly.

    python scripts/check_sdist.py
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _have(module: str) -> bool:
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def _build_sdist(outdir: Path) -> Path | None:
    """Build the sdist into ``outdir``; return its path or None on failure."""
    if _have("build"):
        cmd = [sys.executable, "-m", "build", "--sdist", "--no-isolation", "--outdir", str(outdir)]
        print(f"+ {' '.join(cmd[1:])}", flush=True)
        if subprocess.run(cmd, cwd=REPO_ROOT).returncode != 0:
            return None
    elif _have("hatchling"):
        print("+ hatchling.build.build_sdist (python -m build not installed)", flush=True)
        code = (
            "import sys; from hatchling.build import build_sdist; print(build_sdist(sys.argv[1]))"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code, str(outdir)], cwd=REPO_ROOT, capture_output=True, text=True
        )
        if proc.returncode != 0:
            sys.stderr.write(proc.stdout + proc.stderr)
            return None
    else:
        print(
            "check_sdist: neither `build` nor `hatchling` is installed; run `pip install build hatchling`",
            file=sys.stderr,
        )
        return None
    archives = sorted(outdir.glob("*.tar.gz"))
    if len(archives) != 1:
        print(
            f"check_sdist: expected one sdist in {outdir}, found {len(archives)}", file=sys.stderr
        )
        return None
    return archives[0]


def _unpack(archive: Path, dest: Path) -> Path | None:
    with tarfile.open(archive, "r:gz") as tf:
        if sys.version_info >= (3, 12):
            tf.extractall(dest, filter="data")
        else:
            tf.extractall(dest)
    roots = [p for p in dest.iterdir() if p.is_dir()]
    if len(roots) != 1:
        print(f"check_sdist: unexpected sdist layout: {[p.name for p in roots]}", file=sys.stderr)
        return None
    return roots[0]


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="hop-sdist-") as tmp:
        tmpdir = Path(tmp)
        dist = tmpdir / "dist"
        dist.mkdir()
        archive = _build_sdist(dist)
        if archive is None:
            return 1
        size = archive.stat().st_size
        print(f"sdist: {archive.name} ({size} bytes, {size / 1024:.0f} KiB)", flush=True)
        src = _unpack(archive, tmpdir / "src")
        if src is None:
            return 1
        top = sorted(p.name for p in src.iterdir())
        print(f"sdist top level: {', '.join(top)}", flush=True)

        env = dict(os.environ)
        env.pop("PYTHONPATH", None)  # make sure the unpacked copy is what gets imported
        env.pop("PYTEST_ADDOPTS", None)
        cmd = [sys.executable, "-m", "pytest", "-o", "addopts=", "-q", "-p", "no:cacheprovider"]
        print(f"+ (in unpacked sdist) {' '.join(cmd[1:])}", flush=True)
        rc = subprocess.run(cmd, cwd=src, env=env).returncode
    if rc != 0:
        print(f"check_sdist: pytest in the unpacked sdist failed (exit {rc})", file=sys.stderr)
        return 1
    print("check_sdist: OK - tests pass inside the sdist")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
