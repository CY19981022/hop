"""Session fact extraction (goal / decisions / failed attempts / next steps). OWNER: module E.

Deterministic, offline heuristics over the normalised :class:`~hop.model.Session` - no LLM.
They are intentionally simple and explainable (regexes over assistant/user sentences, tool-call
outcomes, todo-list tool calls) because the pack's *verified* part is the git state; facts are the
"narrative second" layer and are labelled as extracted.

An optional refinement hook (``Refiner``) lets a caller plug in an LLM summariser. It is **never**
on by default, receives only a *redacted* transcript, and its output is re-validated and
re-redacted. Hop itself never calls a model.

Texts are returned unclipped (<= ``HARD_CAP`` chars); clipping to pack limits happens in
:func:`clip_facts` *after* redaction so a cut can never leave half a secret behind.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import replace

from hop.model import Decision, FailedAttempt, Message, Session, SessionFacts, ToolCall
from hop.pack.multihop import real_user_messages

HARD_CAP = 4000
MAX_ITEMS = 8
MAX_QUESTIONS = 5

# Refiner(facts, redacted_transcript) -> refined facts
Refiner = Callable[[SessionFacts, str], SessionFacts]

_NOISE_USER = re.compile(
    r"""(?isx)^\s*(?:
        <(?:environment_context|user_instructions|system-reminder|command-\w+|local-command-\w+|
           ide_\w+|turn_aborted|permissions)\b
        | \#\s*AGENTS\.md\ instructions
        | caveat:\ the\ messages\ below
        | \[request\ interrupted
        | <command-message>
    )"""
)
_ACK = re.compile(r"(?i)^\W*(ok(ay)?|yes|no|y|n|thanks?|continue|go on|好的?|继续|嗯|是的?)\W*$")

# --- sentence level cues (EN + ZH) ----------------------------------------------------------------
_DECISION = re.compile(
    r"""(?ix)(
        \bdecision\b\s*[:：-]
        | \b(?:i(?:'ll|\ will)|we(?:'ll|\ will)|let(?:'s|\ us)|i(?:'m|\ am)\ going\ to|going\ to)\s+
            (?:also\s+|now\s+|instead\s+)?
            (?:use|switch|go\ with|keep|replace|implement|adopt|avoid|move|migrate|rewrite|
               refactor|store|normali[sz]e|convert|treat|make|change|drop|remove|split|merge|
               pin|cache|wrap|rename|extract)\b
        | \bi\ (?:decided|chose|picked|opted)\b | \b(?:decided|chose|opted)\ (?:to|for)\b
        | \bsettled\ on\b | \bstick(?:ing)?\ with\b | \bgoing\ with\b
        | \buse\ [\w`./-]+\ (?:instead\ of|rather\ than)\b
        | \bswitch(?:ed|ing)?\ (?:to|from)\b
        | 决定|选择了?|采用|改用|改为|方案(?:是|为)
    )"""
)
_USER_DIRECTIVE = re.compile(
    r"""(?ix)\b(?:must|must\ not|should\ not|shouldn't|don't|do\ not|never|always|make\ sure|
        prefer|only\ use|avoid|without\ (?:using|adding|changing))\b|必须|不要|不能|禁止|务必|只用|避免"""
)
_FAILED = re.compile(
    r"""(?ix)(
        \b(?:didn't|did\ not|doesn't|does\ not|don't|isn't|wasn't)\ (?:work|help|fix|solve|apply|help)\b
        | \b(?:still|keeps?)\ (?:fail(?:s|ing)?|broken|erroring)\b
        | \b(?:failed|failing|fails|broke|broken|errored|crashed|reverted|rolled\ back|abandon(?:ed)?|
            dead\ end|no\ luck|turned\ out|not\ (?:possible|supported)|unable\ to|can(?:'|no)t\ )\b
        | 无效|没用|失败|不行|回退|回滚|报错|放弃|行不通
    )"""
)
_REASON = re.compile(r"(?i)\b(?:because|since|due to|as)\b\s+(.+)|因为(.+)|由于(.+)")
_NEXT_CUE = re.compile(
    r"""(?ix)(
        \b(?:next(?:\ steps?)?|todo|to-do|remaining|still\ (?:need|has|have|must|to)|
            left\ to\ do|need\ to|needs\ to|should\ (?:also|then|next)|will\ need|follow[- ]?up|
            afterwards|then\ (?:we|i)\ (?:should|need|can|will))\b
        | 下一步|接下来|还需要|还要|待办|未完成|后续|之后需要|需要再
    )"""
)
_NEXT_HEADING = re.compile(
    r"""(?ix)^\W*(?:next\ steps?|todo|to\ do|remaining(?:\ work)?|follow[- ]?ups?|what's\ left|
        open\ items|下一步|接下来|待办|后续|剩余)\W*:?\s*$"""
)
_BULLET = re.compile(r"^\s*(?:[-*+•]|\d+[.)])\s+(?:\[( |x|X)\]\s+)?(.*\S)\s*$")
_MD_EMPHASIS = re.compile(r"[*`]+|(?<!\w)_+|_+(?!\w)")
_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]")
_SENT_SPLIT = re.compile(r"(?<=[.!?。！？])\s+")

_TODO_TOOLS = {"todowrite", "todo_write", "write_todos", "update_plan", "todoread", "update_todos"}
_TODO_TEXT_KEYS = ("content", "step", "description", "text", "title", "task", "activeForm")
_DONE_STATES = {"completed", "complete", "done", "cancelled", "canceled", "skipped"}


# --------------------------------------------------------------------------- text utilities


def _too_short(s: str) -> bool:
    return len(s) < (5 if _CJK.search(s) else 12)


def _squash(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _key(s: str) -> str:
    return re.sub(r"[\W_]+", "", s.lower())


def _prose_lines(text: str) -> Iterable[str]:
    """Lines of ``text`` outside fenced code blocks, without markdown emphasis."""
    in_code = False
    for line in text.splitlines():
        if line.strip().startswith(("```", "~~~")):
            in_code = not in_code
            continue
        if in_code or not line.strip():
            continue
        yield _MD_EMPHASIS.sub("", line)


def _sentences(text: str) -> list[str]:
    out: list[str] = []
    for line in _prose_lines(text):
        body = _BULLET.sub(lambda m: m.group(2), line).strip()
        out.extend(s.strip() for s in _SENT_SPLIT.split(body) if s.strip())
    return out


def _dedupe(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for it in items:
        k = _key(it)
        if k and k not in seen:
            seen.add(k)
            out.append(it)
    return out


def _chat(session: Session, role: str) -> list[Message]:
    return [
        m for m in session.messages if m.role == role and m.kind == "message" and m.text.strip()
    ]


# --------------------------------------------------------------------------- goal


def _human_users(session: Session) -> list[Message]:
    """User turns a human wrote: Hop's own bootstrap prompt is not the goal nor an instruction."""
    return real_user_messages(session.messages)


def _extract_goal(session: Session) -> str:
    for m in _human_users(session):
        text = m.text.strip()
        if _NOISE_USER.match(text) or _ACK.match(text):
            continue
        return text[:HARD_CAP]
    return (session.title or "").strip()


# --------------------------------------------------------------------------- decisions


def _extract_decisions(session: Session) -> list[Decision]:
    out: list[Decision] = []
    for m in _chat(session, "assistant"):
        for s in _sentences(m.text):
            if _too_short(s) or s.endswith("?") or not _DECISION.search(s):
                continue
            rm = _REASON.search(s)
            reason = _squash(next(g for g in rm.groups() if g)) if rm else None
            text = _squash(s[: rm.start()].rstrip(" ,;-—") if rm and rm.start() > 12 else s)
            out.append(Decision(text=text, rationale=reason))
    users = _human_users(session)
    first_goal = _extract_goal(session)
    for m in users:
        for s in _sentences(m.text):
            if _squash(s) == _squash(first_goal):
                continue  # the goal itself is not a "decision"
            if 8 <= len(s) <= 300 and _USER_DIRECTIVE.search(s) and not _NOISE_USER.match(s):
                out.append(Decision(text=_squash(s), rationale="user instruction"))
    seen: set[str] = set()
    uniq: list[Decision] = []
    for d in out:
        if _key(d.text) not in seen:
            seen.add(_key(d.text))
            uniq.append(d)
    return uniq[-MAX_ITEMS:]


# --------------------------------------------------------------------------- failed attempts


def _call_label(tc: ToolCall) -> str:
    a = tc.arguments or {}
    for key in ("command", "cmd", "script", "file_path", "path", "pattern", "url", "query"):
        v = a.get(key)
        if isinstance(v, list):
            v = " ".join(map(str, v))
        if isinstance(v, str) and v.strip():
            return f"{tc.name}: {_squash(v)}"
    return tc.name


def _error_reason(result: str | None) -> str | None:
    lines = [ln.strip() for ln in (result or "").splitlines() if ln.strip()]
    if not lines:
        return None
    for ln in reversed(lines):  # prefer an explicit error line
        if re.search(r"(?i)\b(error|exception|failed|fatal|traceback|not found|denied)\b", ln):
            return ln
    return lines[-1]


def _call_failed(tc: ToolCall) -> bool:
    return bool(tc.is_error) or (tc.exit_code not in (None, 0))


def _extract_failed(session: Session) -> list[FailedAttempt]:
    out: list[FailedAttempt] = []
    # (a) tool calls that failed and were not later repeated successfully
    calls = [tc for m in session.messages for tc in m.tool_calls]
    for i, tc in enumerate(calls):
        if not _call_failed(tc):
            continue
        label = _call_label(tc)
        if any(not _call_failed(c) and _call_label(c) == label for c in calls[i + 1 :]):
            continue
        out.append(FailedAttempt(text=label, reason=_error_reason(tc.result)))
    # collapse repeats of the same failing command
    merged: dict[str, FailedAttempt] = {}
    counts: dict[str, int] = {}
    for fa in out:
        k = _key(fa.text)
        counts[k] = counts.get(k, 0) + 1
        merged[k] = fa  # keep the latest reason
    out = [
        replace(
            fa,
            text=f"{fa.text} (x{counts[_key(fa.text)]})" if counts[_key(fa.text)] > 1 else fa.text,
        )
        for fa in merged.values()
    ]
    # (b) approaches the assistant itself reported as not working
    for m in _chat(session, "assistant"):
        for s in _sentences(m.text):
            if _too_short(s) or s.endswith("?") or not _FAILED.search(s):
                continue
            rm = _REASON.search(s)
            reason = _squash(next(g for g in rm.groups() if g)) if rm else None
            text = _squash(s[: rm.start()].rstrip(" ,;-—") if rm and rm.start() > 12 else s)
            out.append(FailedAttempt(text=text, reason=reason))
    uniq: list[FailedAttempt] = []
    seen: set[str] = set()
    for fa in out:
        if _key(fa.text) not in seen:
            seen.add(_key(fa.text))
            uniq.append(fa)
    return uniq[-MAX_ITEMS:]


# --------------------------------------------------------------------------- next steps


def _todo_items(call: ToolCall) -> list[str]:
    a = call.arguments or {}
    raw = a.get("todos") or a.get("plan") or a.get("items") or []
    out: list[str] = []
    if not isinstance(raw, list):
        return out
    for it in raw:
        if isinstance(it, str):
            out.append(it)
            continue
        if not isinstance(it, dict):
            continue
        status = str(it.get("status", "pending")).lower()
        if status in _DONE_STATES:
            continue
        text = next((str(it[k]) for k in _TODO_TEXT_KEYS if it.get(k)), "")
        if text:
            out.append(
                f"(in progress) {_squash(text)}" if status == "in_progress" else _squash(text)
            )
    return out


def _extract_next_steps(session: Session) -> list[str]:
    steps: list[str] = []
    # 1) the agent's own todo/plan list - last snapshot wins
    todo_calls = [
        tc for m in session.messages for tc in m.tool_calls if tc.name.lower() in _TODO_TOOLS
    ]
    for tc in reversed(todo_calls):
        items = _todo_items(tc)
        if items or tc.arguments.get("todos") or tc.arguments.get("plan"):
            steps.extend(items)
            break
    assistants = _chat(session, "assistant")[-3:]
    # 2) explicit lists: "Next steps:" headings, unchecked checkboxes
    for m in reversed(assistants):
        under_heading = False
        for line in _prose_lines(m.text):
            b = _BULLET.match(line)
            if b and b.group(1) in ("x", "X"):
                continue  # ticked checkbox = done
            if b and (b.group(1) == " " or under_heading):
                steps.append(_squash(b.group(2)))
            elif _NEXT_HEADING.match(line):
                under_heading = True
                continue
            else:
                under_heading = False
    # 3) sentences with a "still need to / next" cue, newest message first
    for m in reversed(assistants):
        for s in _sentences(m.text):
            if not _too_short(s) and len(s) <= 300 and not s.endswith("?") and _NEXT_CUE.search(s):
                steps.append(_squash(s))
    return _dedupe(steps)[:MAX_ITEMS]


def _extract_questions(session: Session) -> list[str]:
    qs: list[str] = []
    for m in _chat(session, "assistant")[-2:]:
        qs.extend(
            _squash(s)
            for s in _sentences(m.text)
            if s.endswith(("?", "？")) and 10 <= len(s) <= 300
        )
    return _dedupe(qs)[-MAX_QUESTIONS:]


# --------------------------------------------------------------------------- public API


def extract_facts(session: Session) -> SessionFacts:
    """Deterministic goal / decisions / failed attempts / next steps / open questions."""
    return SessionFacts(
        goal=_extract_goal(session),
        decisions=_extract_decisions(session),
        failed_attempts=_extract_failed(session),
        next_steps=_extract_next_steps(session),
        open_questions=_extract_questions(session),
    )


def clip_facts(
    facts: SessionFacts, *, goal_chars: int = 1500, item_chars: int = 300
) -> SessionFacts:
    """Clip texts to pack limits (call this *after* redaction)."""

    def c(s: str | None, n: int = item_chars) -> str | None:
        if s is None or len(s) <= n:
            return s
        return s[: n - 1].rstrip() + "…"

    facts.goal = c(facts.goal, goal_chars) or ""
    for d in facts.decisions:
        d.text, d.rationale = c(d.text) or "", c(d.rationale)
    for a in facts.failed_attempts:
        a.text, a.reason = c(a.text) or "", c(a.reason)
    facts.next_steps = [c(s) or "" for s in facts.next_steps]
    facts.open_questions = [c(s) or "" for s in facts.open_questions]
    return facts


def refiner_transcript(
    session: Session, redact: Callable[[str], str], max_chars: int = 12000
) -> str:
    """Compact, **already redacted** transcript to hand to an optional LLM refiner."""
    parts: list[str] = []
    for m in session.messages:
        if m.kind == "message" and m.text.strip():
            parts.append(f"{m.role}: {redact(m.text.strip())}")
    text = "\n\n".join(parts)
    return text[-max_chars:]


def refine_facts(
    facts: SessionFacts, transcript: str, refiner: Refiner | None
) -> tuple[SessionFacts, list[str]]:
    """Apply an optional refiner; return ``(facts, warnings)``. Never raises, never trusts it.

    ``refiner`` is user-supplied code (e.g. an LLM call); it is OFF unless the caller passes one.
    A refiner that raises or returns something that is not :class:`SessionFacts` is ignored.
    """
    if refiner is None:
        return facts, []
    try:
        refined = refiner(replace(facts), transcript)
    except Exception as e:  # third-party hook: must never break packing
        return facts, [f"facts refiner failed ({type(e).__name__}); using heuristic facts"]
    if not isinstance(refined, SessionFacts):
        return facts, ["facts refiner returned an invalid value; using heuristic facts"]
    return refined, ["facts were refined by a user-supplied refiner"]
