"""Usage/rate-limit detection + limit bookkeeping. OWNER: module F (resume/watch).

Three layers, best first (see docs/formats.md#limit-signals):

1. ``Session.limit_events`` produced by the adapters (structured, preferred).
2. ``detect_limit_record(agent, obj)`` - structured detection on *one raw log record* (a JSON line
   of the agent's own session file). Used by ``hop watch --log FILE`` so watching works even
   before an adapter is implemented.
3. ``detect_limit(agent, text)`` - regexes on terminal output / free text (fallback).

``LimitState`` remembers which agents are limited until when, plus the relay history, in
``<cwd>/.hop/limits.json`` (the ``.hop`` dir is self-ignoring). It is what prevents ping-pong
loops: a limited agent is never chosen as a target before its reset time / cooldown passes.
Nothing here reads credentials, OAuth tokens or account files.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from hop.model import LimitEvent

DEFAULT_COOLDOWN = timedelta(hours=1)  # used when the reset time is unknown
STATE_FILE = "limits.json"

# agent -> list of compiled patterns (case-insensitive)
LIMIT_PATTERNS: dict[str, list[re.Pattern[str]]] = {
    "claude": [
        re.compile(r"you(?:'|’)ve hit your (?:\w+[- ]?\w* )?limit", re.I),  # session/weekly/5-hour
        re.compile(r"claude (?:ai )?usage limit reached", re.I),  # legacy
        re.compile(r"too many tokens per day", re.I),
    ],
    "codex": [
        re.compile(r"you(?:'|’)ve hit your usage limit", re.I),
        re.compile(r"usage limit.{0,40}try again at", re.I),
        re.compile(r"usage_limit_exceeded"),
    ],
    "gemini": [
        re.compile(r"RESOURCE_EXHAUSTED", re.I),
        re.compile(r"quota exceeded", re.I),
        re.compile(r"exhausted your (?:capacity|daily quota) on this model", re.I),
        re.compile(r"MODEL_CAPACITY_EXHAUSTED|QUOTA_EXHAUSTED|TerminalQuotaError"),
    ],
    "opencode": [
        re.compile(r"rate[ _-]?limit(?:ed| exceeded| reached)", re.I),
        re.compile(r"usage limit (?:reached|exceeded|hit)", re.I),
        re.compile(r"\b429\b.{0,40}too many requests|too many requests.{0,40}\b429\b", re.I),
    ],
}

_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]")


def strip_ansi(text: str) -> str:
    return _ANSI.sub("", text).replace("\r", "")


def detect_limit(agent: str, text: str, *, now: datetime | None = None) -> LimitEvent | None:
    """Return a LimitEvent if ``text`` looks like ``agent`` hitting a usage limit."""
    clean = strip_ansi(text)
    for pat in LIMIT_PATTERNS.get(agent, []):
        m = pat.search(clean)
        if m:
            start = clean.rfind("\n", 0, m.start()) + 1  # the line holding the match + the rest
            msg = clean[start:].strip()[:500]
            return LimitEvent(
                agent=agent,
                message=msg,
                window=_window_from_text(msg),
                resets_at=parse_resets_at(msg, now=now),
                timestamp=_iso(now or _now()),
            )
    return None


def detect_any(text: str, agents: list[str] | None = None) -> LimitEvent | None:
    """Try every agent's patterns (``agents`` restricts/orders them)."""
    for a in agents or list(LIMIT_PATTERNS):
        ev = detect_limit(a, text)
        if ev:
            return ev
    return None


# --------------------------------------------------------------------------- structured records


def detect_limit_record(agent: str, obj: Any) -> LimitEvent | None:
    """Structured detection on one raw session-log record (already JSON-decoded).

    Shapes per docs/formats.md. Unknown shapes return None (never raise).
    """
    if not isinstance(obj, dict):
        return None
    try:
        if agent == "claude":
            return _claude_record(obj)
        if agent == "codex":
            return _codex_record(obj)
        if agent == "gemini":
            return _gemini_record(obj)
        if agent == "opencode":
            return _opencode_record(obj)
    except (TypeError, ValueError, AttributeError, KeyError):
        return None
    return None


def _claude_record(o: dict[str, Any]) -> LimitEvent | None:
    if o.get("type") != "assistant":
        return None
    api_error = o.get("apiError")
    quota = o.get("quotaLimits") if isinstance(o.get("quotaLimits"), dict) else {}
    text = _claude_text(o.get("message"))
    is_limit = api_error == "usage_limit_reached" or quota.get("status") == "rejected"
    if not is_limit and o.get("isApiErrorMessage") and text:
        is_limit = detect_limit("claude", text) is not None
    if not is_limit:
        return None
    resets = quota.get("resetsAt")
    return LimitEvent(
        agent="claude",
        message=(text or str(api_error or "usage limit"))[:500],
        window=quota.get("rateLimitType") or _window_from_text(text),
        resets_at=_epoch_to_iso(resets) if resets is not None else parse_resets_at(text),
        timestamp=o.get("timestamp"),
    )


def _claude_text(message: Any) -> str:
    if not isinstance(message, dict):
        return ""
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(
            str(b.get("text", ""))
            for b in content
            if isinstance(b, dict) and b.get("type") == "text"
        ).strip()
    return ""


def _codex_record(o: dict[str, Any]) -> LimitEvent | None:
    payload = o.get("payload")
    if o.get("type") != "event_msg" or not isinstance(payload, dict):
        return None
    if payload.get("type") != "error":
        return None
    msg = str(payload.get("message") or "")
    info = payload.get("codex_error_info")
    if info != "usage_limit_exceeded" and detect_limit("codex", msg) is None:
        return None
    return LimitEvent(
        agent="codex",
        message=msg[:500] or "usage_limit_exceeded",
        window=_window_from_text(msg),
        resets_at=parse_resets_at(msg),
        timestamp=o.get("timestamp"),
    )


def _gemini_record(o: dict[str, Any]) -> LimitEvent | None:
    if o.get("type") not in ("error", "warning", "info"):
        return None
    content = o.get("content")
    if isinstance(content, list):
        text = " ".join(str(p.get("text", "")) for p in content if isinstance(p, dict))
    else:
        text = str(content or "")
    ev = detect_limit("gemini", text)
    if ev is None:
        return None
    ev.timestamp = o.get("timestamp") or ev.timestamp
    return ev


def _opencode_record(o: dict[str, Any]) -> LimitEvent | None:
    err = o.get("error")
    if not isinstance(err, dict):  # also accept a message row whose JSON sits in "data"
        data = o.get("data")
        err = data.get("error") if isinstance(data, dict) else None
    if not isinstance(err, dict):
        return None
    data = err.get("data") if isinstance(err.get("data"), dict) else {}
    msg = str(data.get("message") or err.get("message") or "")
    status = data.get("statusCode")
    if status != 429 and not re.search(r"rate[ _-]?limit|usage limit|quota", msg, re.I):
        return None
    return LimitEvent(
        agent="opencode",
        message=(msg or f"{err.get('name', 'APIError')} {status}")[:500],
        window=_window_from_text(msg),
        resets_at=parse_resets_at(msg),
    )


def scan_log_text(agent: str, chunk: str) -> LimitEvent | None:
    """Scan a chunk of a session log: JSON lines structurally, other lines by regex."""
    found: LimitEvent | None = None
    for line in chunk.splitlines():
        s = line.strip()
        if not s:
            continue
        ev = None
        if s[0] in "{[":
            try:
                obj = json.loads(s)
            except ValueError:
                obj = None
            if obj is not None:
                ev = detect_limit_record(agent, obj)
                if ev is None and agent == "gemini" and isinstance(obj, dict):
                    for m in obj.get("messages") or []:  # legacy whole-file .json
                        ev = detect_limit_record("gemini", m) or ev
                if ev is None:
                    continue  # a JSON record that is not a limit: don't regex its raw text
        if ev is None:
            ev = detect_limit(agent, s)
        if ev is not None:
            found = ev  # keep the newest
    return found


# --------------------------------------------------------------------------- reset times

_WINDOWS = [
    (re.compile(r"5-hour|five[_ ]hour|session limit", re.I), "five_hour"),
    (re.compile(r"weekly|seven[_ ]day|7-day", re.I), "seven_day"),
    (re.compile(r"daily|per day", re.I), "daily"),
]


def _window_from_text(text: str) -> str | None:
    for pat, name in _WINDOWS:
        if pat.search(text or ""):
            return name
    return None


_CLAUDE_LEGACY = re.compile(r"usage limit reached\|(\d{9,11})", re.I)
_RESETS_CLOCK = re.compile(
    r"(?:resets|try again at|reset at|retry at)\s+(?:[A-Z][a-z]{2,8} \d{1,2}(?:st|nd|rd|th)?,? \d{4},? )?"
    r"(\d{1,2})(?::(\d{2}))?\s*([ap]\.?m\.?)?(?:\s*\(([A-Za-z_]+/[A-Za-z_/+-]+|UTC)\))?",
    re.I,
)
_RETRY_SECONDS = re.compile(
    r"(?:retry|try again) in (\d+(?:\.\d+)?)\s*(s|sec|seconds?|m|min|minutes?|h|hours?)\b", re.I
)


def parse_resets_at(text: str | None, *, now: datetime | None = None) -> str | None:
    """Best-effort reset time (RFC 3339 UTC) from a limit message; None when unknown.

    Handles ``Claude AI usage limit reached|<epoch>``, ``resets 5:20pm (Asia/Shanghai)``,
    ``Try again at 3:42 PM.`` (local time) and ``retry in 30s``. Ambiguous clock times are taken
    as the next occurrence after ``now``.
    """
    if not text:
        return None
    now = now or _now()
    m = _CLAUDE_LEGACY.search(text)
    if m:
        return _epoch_to_iso(int(m.group(1)))
    m = _RETRY_SECONDS.search(text)
    if m:
        n, unit = float(m.group(1)), m.group(2).lower()
        mult = 3600 if unit.startswith("h") else 60 if unit.startswith("m") else 1
        return _iso(now + timedelta(seconds=n * mult))
    m = _RESETS_CLOCK.search(text)
    if not m:
        return None
    hour, minute, ampm, tzname = int(m.group(1)), int(m.group(2) or 0), m.group(3), m.group(4)
    if ampm:
        pm = ampm.lower().startswith("p")
        if hour == 12:
            hour = 0
        if pm:
            hour += 12
    if not (0 <= hour < 24 and 0 <= minute < 60):
        return None
    tz = _zone(tzname)
    local_now = now.astimezone(tz)
    cand = local_now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if cand <= local_now:
        cand += timedelta(days=1)
    return _iso(cand)


def _zone(name: str | None):
    if not name or name.upper() == "UTC":
        return timezone.utc if name else datetime.now().astimezone().tzinfo
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(name)
    except Exception:  # unknown zone / no tzdata (Windows): fall back to local time
        return datetime.now().astimezone().tzinfo


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def _epoch_to_iso(v: Any) -> str | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if x > 1e12:  # milliseconds
        x /= 1000
    return _iso(datetime.fromtimestamp(x, tz=timezone.utc))


def parse_iso(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# --------------------------------------------------------------------------- state


@dataclass
class LimitState:
    """Which agents are limited until when, plus relay history. JSON in ``.hop/limits.json``."""

    path: Path
    limited: dict[str, dict[str, Any]] = field(default_factory=dict)
    relays: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def for_cwd(cls, cwd: Path) -> LimitState:
        return cls.load(Path(cwd) / ".hop" / STATE_FILE)

    @classmethod
    def load(cls, path: Path) -> LimitState:
        st = cls(path=Path(path))
        try:
            data = json.loads(st.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return st
        if isinstance(data, dict):
            if isinstance(data.get("limited"), dict):
                st.limited = {k: v for k, v in data["limited"].items() if isinstance(v, dict)}
            if isinstance(data.get("relays"), list):
                st.relays = [r for r in data["relays"] if isinstance(r, dict)]
        return st

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        ignore = self.path.parent / ".gitignore"
        if not ignore.exists():
            ignore.write_text("*\n", encoding="utf-8")
        tmp = self.path.with_suffix(".tmp")
        body = {"limited": self.limited, "relays": self.relays[-50:]}
        tmp.write_text(json.dumps(body, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)

    def mark_limited(
        self,
        ev: LimitEvent,
        *,
        now: datetime | None = None,
        cooldown: timedelta = DEFAULT_COOLDOWN,
    ) -> datetime:
        """Record ``ev``; the agent is unavailable until its reset time (or now + cooldown)."""
        now = now or _now()
        until = parse_iso(ev.resets_at)
        if until is None or until <= now:
            until = now + cooldown
        self.limited[ev.agent] = {
            "until": _iso(until),
            "message": ev.message[:200],
            "window": ev.window,
            "recorded_at": _iso(now),
        }
        return until

    def limited_until(self, agent: str, *, now: datetime | None = None) -> datetime | None:
        """Reset time if ``agent`` is still limited at ``now``, else None."""
        rec = self.limited.get(agent)
        until = parse_iso(rec.get("until")) if rec else None
        if until is None or until <= (now or _now()):
            return None
        return until

    def is_limited(self, agent: str, *, now: datetime | None = None) -> bool:
        return self.limited_until(agent, now=now) is not None

    def record_relay(self, source: str | None, target: str, *, now: datetime | None = None) -> None:
        self.relays.append({"from": source, "to": target, "at": _iso(now or _now())})

    def relays_since(self, since: datetime) -> int:
        return sum(1 for r in self.relays if (parse_iso(r.get("at")) or since) > since)
