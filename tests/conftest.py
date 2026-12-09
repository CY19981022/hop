from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


def pytest_collection_modifyitems(config, items):
    if os.environ.get("HOP_E2E") == "1":
        return
    skip = pytest.mark.skip(
        reason="e2e: set HOP_E2E=1 (needs real agent CLIs, see docs/dev-env.md)"
    )
    for item in items:
        if "e2e" in item.keywords:
            item.add_marker(skip)


@pytest.fixture
def fixtures() -> Path:
    return FIXTURES


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A tiny git repo with one commit, one modified file, one staged file, one untracked file."""

    def git(*a: str) -> None:
        subprocess.run(
            ["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid", *a],
            cwd=tmp_path,
            check=True,
            capture_output=True,
        )

    git("init", "-b", "main")
    (tmp_path / "a.py").write_text("print('a')\n")
    (tmp_path / "b.py").write_text("print('b')\n")
    git("add", ".")
    git("commit", "-m", "initial commit")
    (tmp_path / "a.py").write_text("print('a2')\n")  # unstaged modification
    (tmp_path / "b.py").write_text("print('b2')\n")
    git("add", "b.py")  # staged modification
    (tmp_path / "new.txt").write_text("new\n")  # untracked
    return tmp_path
