"""Adapter contract + registry. OWNER: module A (core). Do not edit from adapter branches.

An adapter knows how ONE agent CLI stores its sessions on disk (read side) and how to start
that CLI with a handoff pack (launch side).  Adapters are read-only with respect to agent
data: never write to, lock, or migrate the agent's own files.

Contract notes (v1.1):
* ``SessionRef.updated_at`` and ``Session.updated_at`` both mean the timestamp of the session's
  LAST record, NOT the file mtime. Fall back to mtime only when no record timestamp is readable.
* Resume/fork lineage information stays in ``Session.warnings`` for now (no dedicated field).
* ``detect()`` semantics: True only when the (injected or default) root exists AND is non-empty
  (adapters may be stricter, e.g. require an actual session file); a missing or completely empty
  directory is False. Tests: tests/test_adapters.py::test_detect_*.
* ``LimitEvent`` only represents an actual limit HIT. Its ``used_percent`` (optional) is clamped to
  [0, 100] by the model (values > 100 -> 100; negative / invalid -> ``None``).
* ``Session.usage_percent`` / ``Session.usage_window`` / ``Session.usage_at`` (optional): the newest
  usage reading in the session, ALSO when it is below the limit; ``usage_at`` is its RFC 3339 time.
  All timestamps (``updated_at``, ``usage_at``) keep the source offset (not forced to ``Z``); consumers
  must parse them to aware datetimes and compare in UTC, never compare the strings.
  Use it for "approaching the limit" warnings. Several windows: take the window with the HIGHER
  percentage; on a tie take ``primary`` (or the first window); ``usage_window`` = the window taken.
"""

from __future__ import annotations

import os
import shutil
from abc import ABC, abstractmethod
from pathlib import Path
from typing import ClassVar, Protocol, runtime_checkable

from hop.model import Session, SessionRef


@runtime_checkable
class Adapter(Protocol):
    """Structural contract every adapter satisfies."""

    name: str  # registry key: claude | codex | gemini | opencode
    display_name: str
    implemented: bool  # False for stubs; `hop doctor` and `hop list` use it

    def detect(self) -> bool:
        """True if this agent's session store exists on this machine and is not empty.

        Cheap (no full parsing). An injected/real root that is missing OR an empty directory
        means "not detected" (``False``): an empty dir is not evidence the agent is installed.
        """

    def list_sessions(self, cwd: Path | None = None) -> list[SessionRef]:
        """Sessions newest-first, optionally filtered to those started in ``cwd``."""

    def load(self, session_id: str) -> Session:
        """Fully parse one session into the normalised model. Raise ``SessionNotFound``."""

    def launch(self, pack_path: Path, cwd: Path) -> list[str]:
        """argv that starts this agent in ``cwd`` with the pack injected. Must NOT execute."""


class SessionNotFound(LookupError):
    """Raised by ``Adapter.load`` when the id does not exist."""


class BaseAdapter(ABC):
    """Convenience base: root resolution, ``detect`` default, ``launch`` delegation.

    ``root`` can be injected (tests point it at tests/fixtures/<agent>/...); production code
    passes ``None`` and the adapter resolves its default under ``$HOME`` / env overrides.
    """

    name: ClassVar[str]
    display_name: ClassVar[str]
    binary: ClassVar[str]  # executable looked up on PATH
    implemented: ClassVar[bool] = False

    def __init__(self, root: Path | None = None) -> None:
        self._root = root

    # -- location ---------------------------------------------------------------------
    @abstractmethod
    def default_root(self) -> Path:
        """Where the agent keeps session data by default (honour its env override)."""

    @property
    def root(self) -> Path:
        return self._root if self._root is not None else self.default_root()

    # -- read side --------------------------------------------------------------------
    def detect(self) -> bool:
        """Root exists and, when it is a directory, holds at least one entry (empty dir -> False)."""
        root = self.root
        if not root.exists():
            return False
        if root.is_dir():
            try:
                return any(root.iterdir())
            except OSError:
                return False
        return True

    def cli_path(self) -> str | None:
        return shutil.which(self.binary)

    @abstractmethod
    def list_sessions(self, cwd: Path | None = None) -> list[SessionRef]: ...

    @abstractmethod
    def load(self, session_id: str) -> Session: ...

    # -- launch side (argv tables live in hop/launch.py, owned by module F) -----------
    def launch(self, pack_path: Path, cwd: Path) -> list[str]:
        from hop.launch import build_argv

        return build_argv(self.name, pack_path, cwd)


def home() -> Path:
    return Path(os.environ.get("HOME") or Path.home())


# --------------------------------------------------------------------------- registry

_REGISTRY: dict[str, type[BaseAdapter]] = {}


def register(cls: type[BaseAdapter]) -> type[BaseAdapter]:
    """Class decorator: ``@register`` on each adapter class."""
    if cls.name in _REGISTRY and _REGISTRY[cls.name] is not cls:
        raise ValueError(f"adapter {cls.name!r} already registered")
    _REGISTRY[cls.name] = cls
    return cls


def adapter_names() -> list[str]:
    import hop.adapters  # noqa: F401  (ensures built-ins are imported)

    return list(_REGISTRY)


def get_adapter(name: str, root: Path | None = None) -> BaseAdapter:
    import hop.adapters  # noqa: F401

    try:
        return _REGISTRY[name](root=root)
    except KeyError:
        raise KeyError(f"unknown agent {name!r}; known: {', '.join(_REGISTRY)}") from None


def all_adapters() -> list[BaseAdapter]:
    return [get_adapter(n) for n in adapter_names()]
