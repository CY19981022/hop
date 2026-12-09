"""Shared helpers for module F tests (resume/watch): isolated agent homes + timeout guard.

OWNER: module F. Not a test module itself (no ``test_`` prefix). ``tests/conftest.py`` belongs to
module A, so the autouse fixture lives here and each F test module imports it.
"""

from __future__ import annotations

import faulthandler
import os
import signal
from pathlib import Path

import pytest

# Every env var that can point an adapter at an agent session store (see adapters/*.py).
HOME_VARS = ("HOME", "USERPROFILE", "CLAUDE_CONFIG_DIR", "CODEX_HOME", "GEMINI_CLI_HOME")
XDG_VARS = {
    "XDG_DATA_HOME": ".local/share",
    "XDG_CONFIG_HOME": ".config",
    "XDG_CACHE_HOME": ".cache",
    "XDG_STATE_HOME": ".local/state",
}
TEST_TIMEOUT = 60.0


@pytest.fixture(autouse=True)
def isolated_agent_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point HOME / CLAUDE_CONFIG_DIR / CODEX_HOME / GEMINI_CLI_HOME / XDG_* at a temp dir.

    ``OPENCODE_DB`` is unset so the OpenCode adapter uses the (temporary) XDG data dir.
    """
    home = tmp_path / "isolated-home"
    home.mkdir(exist_ok=True)
    for var in HOME_VARS:
        monkeypatch.setenv(var, str(home))
    for var, sub in XDG_VARS.items():
        monkeypatch.setenv(var, str(home / sub))
    monkeypatch.delenv("OPENCODE_DB", raising=False)
    monkeypatch.delenv("HOP_PREFER", raising=False)
    return home


@pytest.fixture(autouse=True)
def timeout_guard():
    """Fail (don't hang) if a test runs longer than ``TEST_TIMEOUT`` seconds.

    Uses ``faulthandler.dump_traceback_later(exit=True)``; on POSIX also ``SIGALRM`` so the test
    fails with a traceback instead of killing the whole pytest process.
    """
    use_alarm = os.name == "posix" and hasattr(signal, "SIGALRM")

    def _on_alarm(signum, frame):
        faulthandler.dump_traceback()
        raise TimeoutError(f"test exceeded {TEST_TIMEOUT:.0f}s (possible hang in `hop watch`)")

    old = None
    if use_alarm:
        old = signal.signal(signal.SIGALRM, _on_alarm)
        signal.setitimer(signal.ITIMER_REAL, TEST_TIMEOUT)
    else:
        faulthandler.dump_traceback_later(TEST_TIMEOUT, exit=True)
    try:
        yield
    finally:
        if use_alarm:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, old)
        else:
            faulthandler.cancel_dump_traceback_later()
