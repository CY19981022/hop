"""Multi-hop handoffs (Claude -> Codex -> OpenCode). OWNER: module E.

When a session was started by ``hop resume`` / ``hop watch`` its first user message is Hop's own
bootstrap prompt (:data:`hop.launch.BOOTSTRAP`: "First read the Hop handoff pack at {pack} ...").
That message is *not* something the user said, so it must never become the goal, a decision, a
user turn or the latest instruction; instead it names the pack this session continues. This module

* recognises the prompt (built from the ``BOOTSTRAP`` template, never a copied string),
* locates the parent pack (the path in the prompt, else the newest ``<cwd>/.hop/pack-*.json``),
* loads it defensively (missing / corrupt / odd files only produce one warning), and
* inherits goal, decisions, failed attempts, next steps and - when this session ran no tests -
  the last test run,
* inherits the parent's ``latest_instruction`` when, apart from the bootstrap prompt, this session
  has no user turn at all (any new user turn - a new instruction, a resume, or ordinary text -
  means the current session decides).

Everything inherited is merged *before* ``redact_pack`` runs, so it is redacted like any other
text of the pack.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from hop.launch import BOOTSTRAP
from hop.model import HandoffPack, Message, UserTurn

MAX_PARENT_BYTES = 5_000_000
MAX_INHERITED_ITEMS = 12


def _words(s: str) -> str:
    return r"\s+".join(re.escape(w) for w in s.split())


def _build_patterns() -> tuple[re.Pattern[str], re.Pattern[str]]:
    prefix, _, suffix = BOOTSTRAP.partition("{pack}")
    suffix_words = _words(suffix) if suffix.strip() else ""
    full = (
        r"(?s)^\s*" + _words(prefix) + r"\s*(?P<pack>.+?)\s*" + suffix_words
        if suffix_words
        else r"(?s)^\s*" + _words(prefix) + r"\s*(?P<pack>\S+)"
    )
    # a prompt that was cut or reworded after the pack path: still ours, path = next token
    head = r"(?s)^\s*" + _words(prefix) + r"\s*(?P<pack>\S+)"
    return re.compile(full), re.compile(head)


_FULL, _HEAD = _build_patterns()


@dataclass(frozen=True)
class Bootstrap:
    pack: str | None  # the path named in the prompt, if it could be parsed


def parse_bootstrap(text: str) -> Bootstrap | None:
    """``Bootstrap`` when ``text`` is Hop's own launch prompt, else ``None``."""
    m = _FULL.match(text or "") or _HEAD.match(text or "")
    if not m:
        return None
    return Bootstrap(pack=m.group("pack").strip().strip("`'\"") or None)


def is_bootstrap_message(m: Message) -> bool:
    return m.role == "user" and parse_bootstrap(m.text) is not None


def find_bootstrap(messages: Iterable[Message]) -> Bootstrap | None:
    for m in messages:
        if m.role == "user" and (b := parse_bootstrap(m.text)) is not None:
            return b
    return None


def real_user_messages(messages: Sequence[Message]) -> list[Message]:
    """User messages that a human wrote (non-blank ``message`` kind, Hop's bootstrap excluded)."""
    return [
        m
        for m in messages
        if m.role == "user"
        and m.kind == "message"
        and m.text.strip()
        and not is_bootstrap_message(m)
    ]


# --------------------------------------------------------------------------- locating the parent


def _newest_pack_json(cwd: Path) -> Path | None:
    hop_dir = cwd / ".hop"
    try:
        found = [p for p in hop_dir.glob("pack-*.json") if p.is_file()]
        return max(found, key=lambda p: (p.stat().st_mtime_ns, p.name), default=None)
    except OSError:
        return None


def locate_parent(info: Bootstrap, cwd: Path) -> tuple[Path | None, list[str]]:
    """Path of the parent pack's JSON and any warnings. ``(None, [warning])`` when not found."""
    warnings: list[str] = []
    if info.pack:
        raw = Path(info.pack).expanduser()
        named = raw if raw.is_absolute() else cwd / raw
        candidates = [named.with_suffix(".json")] if named.suffix.lower() == ".md" else [named]
        for c in candidates:
            try:
                if c.suffix.lower() == ".json" and c.is_file():
                    return c.resolve(), warnings
            except OSError:
                pass
        warnings.append(f"the bootstrap prompt names pack {info.pack}, which was not found")
    fallback = _newest_pack_json(cwd)
    if fallback is not None:
        if info.pack:
            warnings[-1] += f"; used the newest pack in {cwd / '.hop'} instead: {fallback.name}"
        else:
            warnings.append(f"bootstrap prompt without a pack path; used {fallback.name}")
        return fallback.resolve(), warnings
    warnings.append(
        "this session was started from a Hop handoff pack, but no parent pack could be found; "
        "goal and test results of earlier hops are unavailable"
    )
    return None, warnings


_SHAPE: dict[str, type] = {
    "facts": dict,
    "git": dict,
    "last_test_run": dict,
    "redactions": dict,
    "recent_messages": list,
    "user_messages": list,
    "warnings": list,
}


def valid_latest_instruction(raw: object) -> UserTurn | None:
    """A well-formed ``latest_instruction`` from a parent pack, else ``None``."""
    if not isinstance(raw, dict):
        return None
    turn, text, ts = raw.get("turn"), raw.get("text"), raw.get("timestamp")
    if isinstance(turn, bool) or not isinstance(turn, int) or turn < 1:
        return None
    if not isinstance(text, str) or not text.strip():
        return None
    if ts is not None and not isinstance(ts, str):
        return None
    return UserTurn(turn=turn, text=text, timestamp=ts)


def load_parent(path: Path) -> tuple[HandoffPack | None, str | None]:
    """Parse a pack JSON defensively. Returns ``(pack, None)`` or ``(None, reason)``."""
    return _load_parent(path)[:2]


def _load_parent(path: Path) -> tuple[HandoffPack | None, str | None, object]:
    """``(parent, error, raw latest_instruction)``.

    ``latest_instruction`` is taken out before ``from_dict`` (which would raise on a wrong type)
    and validated separately by the caller, so a damaged field never discards the whole parent.
    """
    try:
        if path.stat().st_size > MAX_PARENT_BYTES:
            return None, f"parent pack {path.name} is too large to inherit from", None
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or "schema_version" not in data:
            return None, f"parent pack {path.name} is not a Hop pack", None
        raw_li = data.pop("latest_instruction", None)
        for key, kind in _SHAPE.items():  # from_dict is lenient: refuse wrongly-shaped sections
            if data.get(key) is not None and not isinstance(data[key], kind):
                return (
                    None,
                    f"parent pack {path.name} is not a Hop pack ({key} has the wrong type)",
                    None,
                )
        return HandoffPack.from_dict(data), None, raw_li
    except Exception as e:  # untrusted file: whatever is wrong, only warn
        return None, f"parent pack {path.name} could not be read ({type(e).__name__})", None


# --------------------------------------------------------------------------- inheriting


def _key(s: str) -> str:
    return re.sub(r"[\W_]+", "", s.lower())


def _merge(parent: list, own: list, text) -> list:
    seen: set[str] = set()
    out = []
    for item in [*parent, *own]:
        k = _key(text(item))
        if k and k not in seen:
            seen.add(k)
            out.append(item)
    return out[-MAX_INHERITED_ITEMS:]


def _norm(s: str) -> str:
    return " ".join(s.split()).rstrip(". …")


def _bootstrap_texts(messages: Sequence[Message]) -> list[str]:
    texts = [_norm(BOOTSTRAP.split("{pack}")[0])]
    texts += [_norm(m.text) for m in messages if is_bootstrap_message(m)]
    return [t for t in texts if t]


def _drop_bootstrap_goal(pack: HandoffPack, messages: Sequence[Message]) -> None:
    """Keep this session's goal unless it is the bootstrap prompt (no usable parent goal).

    Used when the bootstrap prompt was recognised but the parent pack is missing, damaged, or has
    an empty goal.

    Adapters derive a session title from the first user message, which in a relayed session is the
    bootstrap prompt; such a title (or a prefix of it) must not become the goal.
    """
    goal = _norm(pack.facts.goal)
    if not goal:
        return
    for text in _bootstrap_texts(messages):
        if text.startswith(goal) or goal.startswith(text):
            pack.facts.goal = ""
            return


def inherit_from_parent(pack: HandoffPack, messages: Sequence[Message], cwd: Path) -> None:
    """If the session was started by a Hop bootstrap prompt, carry the earlier hops' context over.

    Never raises: a missing or damaged parent pack adds a single warning.
    """
    info = find_bootstrap(messages)
    if info is None:
        return
    path, warns = locate_parent(info, cwd)
    pack.warnings.extend(warns)
    if path is None:
        _drop_bootstrap_goal(pack, messages)
        return
    parent, err, raw_li = _load_parent(path)
    if parent is None:
        pack.warnings.append(f"{err}; goal and test results of earlier hops are unavailable")
        _drop_bootstrap_goal(pack, messages)
        return
    pack.parent_pack = str(path)
    f, pf = pack.facts, parent.facts
    # a relayed session keeps the goal of the pack it continues: later user turns (supplements,
    # direction changes) and a session title generated from the bootstrap prompt never replace it
    if pf.goal.strip():
        f.goal = pf.goal
    else:  # the parent has no goal: fall back to this session's, minus the bootstrap prompt
        _drop_bootstrap_goal(pack, messages)
    f.decisions = _merge(pf.decisions, f.decisions, lambda d: d.text)
    f.failed_attempts = _merge(pf.failed_attempts, f.failed_attempts, lambda a: a.text)
    inherited_steps = not f.next_steps and bool(pf.next_steps)
    if inherited_steps:
        f.next_steps = list(pf.next_steps)
    if raw_li is not None and not real_user_messages(messages):
        # nobody said anything new since the handoff: the earlier direction still stands
        li = valid_latest_instruction(raw_li)
        if li is None:
            pack.warnings.append(
                f"parent pack {path.name}: latest_instruction is damaged and was not inherited"
            )
        else:
            pack.latest_instruction = li
            pack.warnings.append(
                f"latest instruction inherited from the parent pack {path.name} "
                "(no new user turn in this session)"
            )
    if pack.last_test_run is None and parent.last_test_run is not None:
        pack.last_test_run = parent.last_test_run
        pack.warnings.append(
            f"last test run inherited from the parent pack {path.name} (no test ran in this session)"
        )
    if inherited_steps:
        from hop.pack.instruction import (
            SUPERSEDED,
            restore_steps,
            strip_superseded,
        )  # avoid a cycle

        if pack.latest_instruction is None:
            # the direction that demoted these steps is no longer in force
            f.next_steps = restore_steps(f.next_steps)
        else:  # still in force: keep one label each (builder re-applies the rules afterwards)
            f.next_steps = [
                SUPERSEDED + strip_superseded(x) if x.startswith(SUPERSEDED) else x
                for x in f.next_steps
            ]
