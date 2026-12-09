"""Markdown renderer for HandoffPack. OWNER: module E.

Layout (headings are part of the contract; ``## Next steps`` comes first on purpose so the
receiving agent sees what to do before anything else)::

    # Hop handoff pack
    ## Next steps  ·  ## Goal  ·  ## Repo state (verified)  ·  ## Last test run
    ## Files touched in the session  ·  ## User messages  ·  ## Decisions
    ## Failed attempts (do not repeat)
    ## Open questions  ·  ## Why the handoff happened  ·  ## Conversation tail

Rendering is injection-safe: code blocks use a fence longer than any backtick run inside the
content, free text from the session is quoted (``>``) so it cannot forge headings of its own, and
single-line fields are whitespace-normalised.
"""

from __future__ import annotations

import re

from hop.model import HandoffPack, UserTurn
from hop.pack.budget import estimate_tokens
from hop.pack.sensitive import is_sensitive_path

MAX_STATUS_LINES = 100
MAX_STASHES_SHOWN = 20
_FALLBACK_NEXT = (
    "_No explicit next steps were recorded in the session._ Start from **Repo state** below, "
    "re-run the tests, then continue towards the **Goal**."
)


def _longest_run(text: str, ch: str = "`") -> int:
    runs = re.findall(re.escape(ch) + "+", text)
    return max((len(r) for r in runs), default=0)


def fence(text: str, info: str = "") -> list[str]:
    """Lines of a fenced code block whose fence cannot be closed by ``text`` itself."""
    f = "`" * max(3, _longest_run(text) + 1)
    return [f + info, text.rstrip("\n"), f]


def code(s: str) -> str:
    """Inline code span that survives backticks in ``s``."""
    s = " ".join(s.split())
    if "`" not in s:
        return f"`{s}`"
    f = "`" * (_longest_run(s) + 1)
    return f"{f} {s} {f}"


def _line(s: str) -> str:
    return " ".join(s.split())


def _quote(text: str) -> list[str]:
    return [("> " + ln).rstrip() for ln in text.strip().splitlines()] or [">"]


def _bullets(items: list[str]) -> list[str]:
    return [f"- {_line(i)}" for i in items] if items else ["_none recorded_"]


def _omitted_note(n: int, first: int, last: int) -> str:
    what = f"turn {first}" if first == last else f"turns {first}-{last}"
    return f"_… {n} user {'turn' if n == 1 else 'turns'} omitted ({what}) to fit the size budget …_"


def _user_messages(turns: list[UserTurn]) -> list[str]:
    """All kept user turns in order, ``Turn N`` each; gaps in the numbering are reported."""
    out: list[str] = []
    prev = 0
    for t in turns:
        if t.turn - prev > 1:
            out += [_omitted_note(t.turn - prev - 1, prev + 1, t.turn - 1), ""]
        out += [
            f"**Turn {t.turn}**" + (f"  ·  {t.timestamp}" if t.timestamp else ""),
            *_quote(t.text),
            "",
        ]
        prev = t.turn
    return out[:-1] if out else out


def render_markdown(pack: HandoffPack) -> str:
    g, f = pack.git, pack.facts
    src = pack.source_agent or "(repo state only)"
    out: list[str] = [
        f"# Hop handoff pack  ·  {src} → {pack.target_agent or 'any agent'}",
        "",
        f"- created: {pack.created_at}  ·  hop {pack.hop_version}  ·  schema {pack.schema_version}",
        f"- working dir: {code(pack.cwd)}"
        + (f"  ·  session: {code(pack.session_id)}" if pack.session_id else ""),
        "",
        "> Start with **Next steps**. Verified state first, narrative second: *Repo state* was read"
        " from git at pack time; session facts were extracted heuristically from the previous"
        " agent's log. Re-check with `git status`.",
        "",
        "## Next steps",
    ]
    li = pack.latest_instruction
    if li is not None:
        out += [
            f"**最新指令 / Latest instruction** (user turn {li.turn}) - this overrides every earlier "
            "plan, including the steps below; follow it first:",
            *_quote(li.text),
            "",
        ]
    out += [f"{i}. {_line(s)}" for i, s in enumerate(f.next_steps, 1)] or (
        [] if li is not None else [_FALLBACK_NEXT]
    )
    out += ["", "## Goal"]
    out += _quote(f.goal) if f.goal else ["_unknown - no session attached_"]
    out += ["", "## Repo state (verified)"]
    if not g.is_repo:
        out += [f"_not a git repository_ ({_line(g.error or 'unknown')})"]
    else:
        up = (
            f" (upstream {code(g.upstream)}, ahead {g.ahead}, behind {g.behind})"
            if g.upstream
            else ""
        )
        branch = "detached HEAD" if g.branch == "HEAD" else code(g.branch or "unknown")
        out += [
            f"- branch: {branch}{up}  ·  HEAD: {code((g.head or 'no commits')[:12])}"
            + ("  ·  linked worktree" if g.worktree else ""),
            f"- working tree: {'DIRTY' if g.dirty else 'clean'}",
        ]
        if g.operation:
            out.append(f"- in-progress git operation: **{g.operation}**")
        if g.status:
            out += ["", "### Changed files"]
            for s in g.status[:MAX_STATUS_LINES]:
                note = ""
                if is_sensitive_path(s.path):
                    note = "  _(sensitive file; content withheld)_"
                elif s.state == "untracked":
                    note = "  _(path only; content not included)_"
                out.append(
                    f"- {code(s.state + (' (staged)' if s.staged else ''))} {_line(s.path)}"
                    + (f" ← {_line(s.orig_path)}" if s.orig_path else "")
                    + note
                )
            if len(g.status) > MAX_STATUS_LINES:
                out.append(f"- … {len(g.status) - MAX_STATUS_LINES} more (see `git status`)")
        if g.diff_stat:
            out += ["", "### Diff stat", *fence(g.diff_stat)]
        if g.diff:
            note = (
                " (size-limited: most important files first; see diff stat for the rest)"
                if g.diff_truncated
                else ""
            )
            out += [
                "",
                f"<details><summary>Diff vs HEAD{note}</summary>",
                "",
                *fence(g.diff, "diff"),
                "",
                "</details>",
            ]
        elif g.diff_truncated:
            out += ["", "_Diff omitted to respect the pack size budget; run `git diff HEAD`._"]
        if g.withheld_paths:
            out += [
                "",
                "### Withheld from this pack",
                "Content of these files is not included (sensitive file, or cut to fit the size budget):",
                *[f"- {_line(p)}" for p in g.withheld_paths[:50]],
            ]
            if len(g.withheld_paths) > 50:
                out.append(f"- … {len(g.withheld_paths) - 50} more")
        if g.recent_commits:
            out += ["", "### Recent commits"]
            out += [f"- {code(c.sha[:8])} {_line(c.subject)}" for c in g.recent_commits]
        if g.stashes:
            out += ["", "### Stashes"]
            for sh in g.stashes[:MAX_STASHES_SHOWN]:
                out.append(
                    f"- {code(sh.ref)}"
                    + (f" {sh.date}" if sh.date else "")
                    + f" - {_line(sh.message)}"
                )
                if sh.stat:
                    out += fence(sh.stat)
            if len(g.stashes) > MAX_STASHES_SHOWN:
                out.append(f"- … {len(g.stashes) - MAX_STASHES_SHOWN} more (`git stash list`)")
    out += ["", "## Last test run"]
    t = pack.last_test_run
    if t:
        out += [
            f"- command: {code(t.command or 'n/a')}  ·  exit code: {t.exit_code}  ·  source: {t.source}"
            + (f"  ·  at {t.timestamp}" if t.timestamp else ""),
            f"- result: {_line(t.summary) or 'n/a'}",
        ]
        if t.output_tail:
            out += fence(t.output_tail)
    else:
        out += ["_no test run recorded_"]
    out += ["", "## Files touched in the session"]
    out += [
        f"- {code(ft.action)} {_line(ft.path)}" + (f" ×{ft.count}" if ft.count > 1 else "")
        for ft in pack.files_touched
    ] or ["_none recorded_"]
    if pack.user_messages:
        out += ["", "## User messages", *_user_messages(pack.user_messages)]
    out += [
        "",
        "## Decisions",
        *_bullets([d.text + (f" - {d.rationale}" if d.rationale else "") for d in f.decisions]),
    ]
    out += [
        "",
        "## Failed attempts (do not repeat)",
        *_bullets([a.text + (f" - {a.reason}" if a.reason else "") for a in f.failed_attempts]),
    ]
    if f.open_questions:
        out += ["", "## Open questions", *_bullets(f.open_questions)]
    if pack.limit_event:
        out += ["", "## Why the handoff happened", *_quote(pack.limit_event.message)]
    if pack.recent_messages:
        out += ["", "## Conversation tail"]
        for m in pack.recent_messages:
            out += [f"**{m.role}:**", *_quote(m.text), ""]
    out += [
        "",
        "---",
        f"redactions: {pack.redactions.count}"
        + (
            f" ({', '.join(f'{k}×{v}' for k, v in sorted(pack.redactions.kinds.items()))})"
            if pack.redactions.kinds
            else ""
        ),
    ]
    if pack.warnings:
        out += ["", "warnings:"] + [f"- {_line(w)}" for w in pack.warnings]
    body = "\n".join(out).rstrip() + "\n"
    return body + f"size: ~{estimate_tokens(body) + 8} tokens (estimate)\n"
