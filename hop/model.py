"""Stable data contracts for Hop. OWNER: module A (core).

Everything that crosses a module boundary is one of the dataclasses below:

    adapters  --(Session)-->  pack builder  --(HandoffPack)-->  renderer / resume launcher / MCP

Rules (see docs/ARCHITECTURE.md):
* Only the core owner edits this file. Everyone else opens an issue/PR against it.
* Additive, optional fields are a *minor* change; renames/removals bump ``SCHEMA_VERSION``.
* ``schemas/handoff-pack.schema.json`` is GENERATED from this file
  (``python scripts/gen_schema.py``) and a test fails if it is stale.
"""

from __future__ import annotations

import dataclasses
import types
import typing
from dataclasses import dataclass, field
from typing import Any, Literal, TypeVar, Union

SCHEMA_VERSION = "0.1"

Role = Literal["user", "assistant", "system", "tool"]
MessageKind = Literal["message", "thinking", "summary", "error", "limit"]
FileAction = Literal["read", "edit", "create", "delete", "rename", "unknown"]
GitFileState = Literal[
    "modified", "added", "deleted", "renamed", "copied", "untracked", "conflicted", "unknown"
]
AgentName = Literal["claude", "codex", "gemini", "opencode"]
AGENT_NAMES: tuple[str, ...] = typing.get_args(AgentName)


# --------------------------------------------------------------------------- session model


@dataclass
class ToolCall:
    """One tool invocation made by the agent, with its result if recorded."""

    id: str
    name: str  # agent-native tool name (Bash, shell, run_shell_command, bash, ...)
    arguments: dict[str, Any] = field(default_factory=dict)
    result: str | None = None  # stringified output, adapters may truncate (<= 20_000 chars)
    is_error: bool = False
    exit_code: int | None = None  # for shell-like tools, when known
    timestamp: str | None = None  # RFC 3339


@dataclass
class Message:
    """One conversational turn element, normalised across agents."""

    role: Role
    text: str = ""
    kind: MessageKind = "message"
    timestamp: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)
    id: str | None = None  # agent-native id (uuid, message id, ...)
    model: str | None = None


@dataclass
class FileTouch:
    """A file the agent read/edited during the session (repo-relative when possible)."""

    path: str
    action: FileAction = "unknown"
    count: int = 1


@dataclass
class TestRun:
    """A test-suite execution (from the session log or re-detected from the repo)."""

    __test__ = False  # not a pytest class

    command: str
    exit_code: int | None = None
    passed: int | None = None
    failed: int | None = None
    summary: str = ""  # one-line summary, e.g. "2 failed, 14 passed in 1.2s"
    output_tail: str = ""  # last ~40 lines (redacted at pack time)
    timestamp: str | None = None
    source: Literal["session", "repo"] = "session"


def clamp_percent(value: Any) -> float | None:
    """Normalise a usage percentage: clamp to [0, 100]; negative / non-numeric / bool / NaN -> None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    v = float(value)
    if v != v or v < 0 or v in (float("inf"), float("-inf")):
        return None
    return min(v, 100.0)


@dataclass
class LimitEvent:
    """A usage / rate limit the source agent HIT (drives `hop watch`).

    Only actual limit hits belong here - readings below 100 % go to ``Session.usage_percent``.
    ``used_percent`` is clamped to [0, 100] on construction (values > 100 -> 100); negative,
    non-numeric, bool or NaN values become ``None``.
    """

    agent: str
    message: str
    window: str | None = None  # five_hour | seven_day | daily | ...
    resets_at: str | None = None  # RFC 3339 if known
    timestamp: str | None = None
    used_percent: float | None = None  # clamped to [0, 100]; negative / non-numeric / NaN -> None

    def __post_init__(self) -> None:
        self.used_percent = clamp_percent(self.used_percent)


@dataclass
class SessionRef:
    """Cheap listing entry returned by ``Adapter.list_sessions`` (no full parse).

    ``updated_at`` = timestamp of the session's LAST record (same meaning as ``Session.updated_at``);
    fall back to file mtime only when no record timestamp can be read.
    """

    agent: str
    session_id: str
    cwd: str | None = None
    updated_at: str | None = None
    title: str | None = None
    path: str | None = None  # file/db the session lives in
    git_branch: str | None = None  # optional, when cheap to read from the session header
    model: str | None = None  # optional, when cheap to read from the session header


@dataclass
class Session:
    """A full normalised coding-agent session. Produced only by adapters.

    ``usage_percent`` / ``usage_window``: the newest usage reading found in the session log,
    including readings below the limit (unlike ``limit_events``, which only holds limit hits).
    ``usage_percent`` is clamped to [0, 100]; negative / invalid -> ``None``. ``usage_at`` is the
    RFC 3339 time of that reading.

    Several windows (e.g. primary/secondary): ``usage_percent`` is the reading of the window with the
    HIGHER percentage; on a tie take ``primary`` (or the first window). ``usage_window`` records the
    window that was taken.
    """

    agent: str
    session_id: str
    cwd: str | None = None
    started_at: str | None = None
    updated_at: str | None = None  # timestamp of the LAST record; file mtime only as a fallback
    git_branch: str | None = None
    model: str | None = None
    agent_version: str | None = None
    title: str | None = None
    source_path: str | None = None
    messages: list[Message] = field(default_factory=list)
    files_touched: list[FileTouch] = field(default_factory=list)
    test_runs: list[TestRun] = field(default_factory=list)
    limit_events: list[LimitEvent] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)  # parse problems, unknown record types
    usage_percent: float | None = None  # newest usage reading of the session, 0-100 (also < 100)
    usage_window: str | None = None  # window the reading refers to (adapter's wording)
    usage_at: str | None = None  # RFC 3339 time of the usage_percent reading

    def __post_init__(self) -> None:
        self.usage_percent = clamp_percent(self.usage_percent)


# --------------------------------------------------------------------------- pack model


@dataclass
class GitFileStatus:
    path: str
    state: GitFileState = "unknown"
    staged: bool = False
    orig_path: str | None = None  # for renames


@dataclass
class GitCommit:
    sha: str
    subject: str
    author: str | None = None
    date: str | None = None


@dataclass
class GitStash:
    """One ``git stash list`` entry. message/stat are redacted at pack time."""

    ref: str  # stash@{0}
    message: str
    date: str | None = None  # RFC 3339 if known
    stat: str = ""  # optional short ``git stash show --stat``


@dataclass
class GitState:
    """Ground truth collected from the repo at pack time (never from an LLM)."""

    is_repo: bool = False
    root: str | None = None
    branch: str | None = None
    head: str | None = None
    upstream: str | None = None
    ahead: int | None = None
    behind: int | None = None
    dirty: bool = False
    status: list[GitFileStatus] = field(default_factory=list)
    diff_stat: str = ""
    diff: str = ""  # unified diff (staged+unstaged, tracked files), truncated
    diff_truncated: bool = False
    recent_commits: list[GitCommit] = field(default_factory=list)
    worktree: bool = False  # True when cwd is a linked worktree
    error: str | None = None
    operation: str | None = (
        None  # in-progress git operation: merge | rebase | cherry-pick | bisect ...
    )
    withheld_paths: list[str] = field(default_factory=list)  # left out of the pack (redaction/size)
    stashes: list[GitStash] = field(default_factory=list)  # newest first, as ``git stash list``


@dataclass
class Decision:
    text: str
    rationale: str | None = None


@dataclass
class FailedAttempt:
    text: str
    reason: str | None = None


@dataclass
class SessionFacts:
    """Facts extracted from the session (heuristics first, optional LLM later)."""

    goal: str = ""
    decisions: list[Decision] = field(default_factory=list)
    failed_attempts: list[FailedAttempt] = field(default_factory=list)
    next_steps: list[str] = field(default_factory=list)
    open_questions: list[str] = field(default_factory=list)


@dataclass
class RedactionReport:
    count: int = 0
    kinds: dict[str, int] = field(default_factory=dict)  # kind -> occurrences


@dataclass
class PackMessage:
    """A trimmed message kept in the pack's conversation tail."""

    role: Role
    text: str
    timestamp: str | None = None


@dataclass
class UserTurn:
    """A user message kept verbatim-ish (truncated/redacted by the builder) in the pack."""

    turn: int  # 1-based position among the session's user turns
    text: str
    timestamp: str | None = None


@dataclass
class HandoffPack:
    """The artefact handed to the target agent. Versioned; see schemas/."""

    schema_version: str = SCHEMA_VERSION
    hop_version: str = ""
    created_at: str = ""  # RFC 3339 UTC
    source_agent: str | None = None  # None when built from repo state only
    target_agent: str | None = None
    session_id: str | None = None
    cwd: str = ""
    parent_pack: str | None = None  # path of the pack this one continues (multi-hop handoff)
    facts: SessionFacts = field(default_factory=SessionFacts)
    git: GitState = field(default_factory=GitState)
    files_touched: list[FileTouch] = field(default_factory=list)
    last_test_run: TestRun | None = None
    recent_messages: list[PackMessage] = field(default_factory=list)
    user_messages: list[UserTurn] = field(default_factory=list)  # all user turns, budgeted
    latest_instruction: UserTurn | None = None  # newest user turn that changes direction
    limit_event: LimitEvent | None = None
    redactions: RedactionReport = field(default_factory=RedactionReport)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return to_dict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HandoffPack:
        return from_dict(cls, data)


# --------------------------------------------------------------------------- (de)serialisation

T = TypeVar("T")


def to_dict(obj: Any) -> Any:
    """Dataclass -> plain JSON-able structure."""
    return dataclasses.asdict(obj) if dataclasses.is_dataclass(obj) else obj


def _hints(cls: type) -> dict[str, Any]:
    return typing.get_type_hints(cls, globalns=globals())


def _convert(tp: Any, value: Any) -> Any:
    origin = typing.get_origin(tp)
    if value is None:
        return None
    if origin in (Union, types.UnionType):
        args = [a for a in typing.get_args(tp) if a is not type(None)]
        return _convert(args[0], value) if len(args) == 1 else value
    if origin is list:
        (inner,) = typing.get_args(tp)
        return [_convert(inner, v) for v in value]
    if origin is dict:
        return dict(value)
    if dataclasses.is_dataclass(tp):
        return from_dict(tp, value)
    return value


def from_dict(cls: type[T], data: dict[str, Any]) -> T:
    """Inverse of :func:`to_dict`. Unknown keys are ignored (forward compatible)."""
    hints = _hints(cls)
    kwargs = {
        f.name: _convert(hints[f.name], data[f.name])
        for f in dataclasses.fields(cls)  # type: ignore[arg-type]
        if f.name in data
    }
    return cls(**kwargs)


# --------------------------------------------------------------------------- JSON schema


def _schema_for(tp: Any, defs: dict[str, Any]) -> dict[str, Any]:
    origin = typing.get_origin(tp)
    if tp is Any:
        return {}
    if tp is str:
        return {"type": "string"}
    if tp is bool:
        return {"type": "boolean"}
    if tp is int:
        return {"type": "integer"}
    if tp is float:
        return {"type": "number"}
    if origin is Literal:
        return {"enum": list(typing.get_args(tp))}
    if origin in (Union, types.UnionType):
        args = typing.get_args(tp)
        return {"anyOf": [_schema_for(a, defs) for a in args]}
    if tp is type(None):
        return {"type": "null"}
    if origin is list:
        (inner,) = typing.get_args(tp)
        return {"type": "array", "items": _schema_for(inner, defs)}
    if origin is dict:
        _, vt = typing.get_args(tp)
        return {"type": "object", "additionalProperties": _schema_for(vt, defs)}
    if dataclasses.is_dataclass(tp):
        name = tp.__name__
        if name not in defs:
            defs[name] = {}  # placeholder to stop recursion
            hints = _hints(tp)
            props, required = {}, []
            for f in dataclasses.fields(tp):
                props[f.name] = _schema_for(hints[f.name], defs)
                if f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING:
                    required.append(f.name)  # optional (has a default) => may be absent
            defs[name] = {
                "type": "object",
                "properties": props,
                "required": required,
                "additionalProperties": False,
            }
        return {"$ref": f"#/$defs/{name}"}
    raise TypeError(f"unsupported type in model: {tp!r}")


def handoff_pack_schema() -> dict[str, Any]:
    """JSON Schema (draft 2020-12) for :class:`HandoffPack`, derived from the dataclasses."""
    defs: dict[str, Any] = {}
    root = _schema_for(HandoffPack, defs)
    schema: dict[str, Any] = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://github.com/CY19981022/hop/schemas/handoff-pack.schema.json",
        "title": "Hop HandoffPack",
        "description": f"Hop handoff pack, schema_version {SCHEMA_VERSION}.",
        **defs[root["$ref"].rsplit("/", 1)[1]],
    }
    schema["properties"]["schema_version"] = {"const": SCHEMA_VERSION}
    schema["$defs"] = {k: v for k, v in defs.items() if k != "HandoffPack"}
    return schema
