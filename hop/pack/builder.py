"""Pack builder entry points. OWNER: module E.

Pipeline (see docs/ARCHITECTURE.md)::

    Session --facts------> SessionFacts  ┐
    repo    --git--------> GitState       ├-> HandoffPack --redact--> fit to token budget --> md/json
    Session/repo --tests-> TestRun        ┘

Ordering matters for safety: secrets are redacted on the **full-length** text and only then is the
text clipped / the diff cut to size, so truncation can never leave half a secret visible.
"""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from pathlib import Path

import hop
from hop.model import HandoffPack, Message, PackMessage, Session, UserTurn
from hop.pack.budget import bytes_for_tokens, estimate_tokens, select_diff
from hop.pack.clock import now_rfc3339, now_utc
from hop.pack.facts import (
    Refiner,
    clip_facts,
    extract_facts,
    refine_facts,
    refiner_transcript,
)
from hop.pack.git import MAX_STASHES, collect_git_state
from hop.pack.instruction import latest_instruction, strip_superseded, supersede_steps
from hop.pack.multihop import find_bootstrap, inherit_from_parent, real_user_messages
from hop.pack.redact import Redactor, redact_pack
from hop.pack.render import render_markdown
from hop.pack.sensitive import diff_paths, split_diff
from hop.pack.tests_detect import is_failing, last_test_run, rerun_tests

TAIL_BUDGET_CHARS = 6_000  # conversation tail: characters kept in total (no fixed message count)
TAIL_USER_CHARS = 1_500  # per user message in the tail ...
TAIL_OTHER_CHARS = 300  # ... assistant / tool / system messages are compressed to a short summary
USER_TURN_CHARS = 2_000  # per user turn; longer ones are cut and say so
USER_TOTAL_CHARS = 12_000  # all user turns together (also capped at 25% of --max-tokens)
USER_BUDGET_SHARE = 0.25
MIN_USER_PIECE = 200  # a turn is only added (clipped) when at least this much budget remains
MIN_TAIL_PIECE = 80  # stop adding messages when less than this many characters remain
TAIL_CHARS = 1500
MAX_MESSAGE_CHARS = 20_000  # cap before redaction, only to bound work on absurd messages
DEFAULT_MAX_TOKENS = 12_000
HARD_DIFF_BYTES = 4_000_000
MAX_NEXT_STEPS = 10
MAX_READ_FILES = 15
MAX_EDITED_FILES = 60
_WRITE_ACTIONS = {"edit", "create", "delete", "rename"}
_FILE_ORDER = {"edit": 0, "create": 0, "delete": 0, "rename": 0, "unknown": 1, "read": 2}


def build_pack(
    cwd: Path,
    session: Session | None = None,
    *,
    target: str | None = None,
    redact: bool = True,
    rerun_tests: bool | str | Sequence[str] = False,
    rerun_timeout: float = 300.0,
    max_tokens: int | None = DEFAULT_MAX_TOKENS,
    refiner: Refiner | None = None,
    created_at: str | None = None,
) -> HandoffPack:
    """Build a redacted HandoffPack from the repo at ``cwd`` and (optionally) a Session.

    With ``session=None`` the pack carries repo ground truth only (git state) - still useful
    for a cold start in a different agent.

    * ``rerun_tests``: ``True`` re-runs the auto-detected test command in ``cwd``; a string / argv
      runs that command instead. The fresh result (``source="repo"``) replaces the session's last
      test run in the pack. Off by default: it executes project code.
    * ``max_tokens``: approximate size budget of the rendered markdown (``None``/``0`` = no
      budget). The diff is cut per file by importance; messages are trimmed.
    * ``refiner``: optional ``(facts, redacted_transcript) -> facts`` hook (e.g. an LLM call).
      Off by default; Hop itself never calls a model.
    * ``created_at``: RFC 3339 timestamp to stamp the pack with (default: now, or
      ``SOURCE_DATE_EPOCH`` when set - see :mod:`hop.pack.clock`). The clock is read once per build.
    """
    cwd = Path(cwd).resolve()
    redactor = Redactor() if redact else None
    pack = HandoffPack(
        hop_version=hop.__version__,
        created_at=created_at or now_rfc3339(),
        target_agent=target,
        cwd=str(cwd),
        git=collect_git_state(
            cwd,
            max_diff_bytes=HARD_DIFF_BYTES,
            redact=redactor.redact if redactor else None,
        ),
    )
    if not pack.git.is_repo:
        pack.warnings.append(f"{cwd} is not a git repository; repo state is empty")
    elif len(pack.git.stashes) >= MAX_STASHES:
        pack.warnings.append(f"git stash list capped at {MAX_STASHES} entries (there may be more)")
    if session is not None:
        _attach_session(pack, session, redactor, refiner)
    else:
        pack.warnings.append("built from repo state only (no agent session attached)")

    if rerun_tests:
        _attach_rerun(pack, cwd, rerun_tests, rerun_timeout)
    if session is not None:  # started from a Hop bootstrap prompt? carry earlier hops' context over
        inherit_from_parent(pack, session.messages, cwd)

    _add_ground_truth_steps(pack, cwd)
    if pack.latest_instruction is not None:  # the newest direction overrides older plans
        pack.facts.next_steps = supersede_steps(pack.facts.next_steps, pack.latest_instruction.text)
    if redactor is not None:
        redact_pack(pack, redactor)  # on full-length text; clipping happens afterwards
    _fit(pack, max_tokens or 0, _priority_paths(pack, cwd))
    return pack


def _tail_cost(role: str, text: str) -> int:
    cap = TAIL_USER_CHARS if role == "user" else TAIL_OTHER_CHARS
    return min(len(text), cap)


def select_tail(messages: Sequence[Message]) -> list[PackMessage]:
    """Conversation tail chosen by a character budget instead of a fixed message count.

    Walking backwards from the newest message, messages are kept while the budget lasts. User
    messages are kept (almost) in full and are *preferred*: when the next older message does not
    fit, older assistant/tool messages are skipped and the walk continues looking for user
    messages. Assistant/tool/system messages are compressed to ``TAIL_OTHER_CHARS`` characters
    (their beginning), so a long tool dump cannot crowd out the user's instructions.
    """
    human = {id(m) for m in real_user_messages(messages)}
    candidates = [
        m
        for m in messages
        if m.kind == "message"
        and m.text.strip()
        and (m.role != "user" or id(m) in human)  # drop Hop's bootstrap prompt
    ]
    chosen: dict[int, PackMessage] = {}
    used = 0

    def take(i: int, m: Message) -> None:
        nonlocal used
        text = m.text.strip()[:MAX_MESSAGE_CHARS]
        room = TAIL_BUDGET_CHARS - used
        cap = TAIL_USER_CHARS if m.role == "user" else TAIL_OTHER_CHARS
        shown = _clip(text, min(cap, room))
        chosen[i] = PackMessage(role=m.role, text=shown, timestamp=m.timestamp)
        used += len(shown)

    # pass 1: user turns, newest first - they get the budget before anything else
    for i in reversed(range(len(candidates))):
        if candidates[i].role == "user" and TAIL_BUDGET_CHARS - used >= MIN_TAIL_PIECE:
            take(i, candidates[i])
    # pass 2: everything else, newest first, with whatever budget is left
    for i in reversed(range(len(candidates))):
        if i not in chosen and TAIL_BUDGET_CHARS - used >= MIN_TAIL_PIECE:
            take(i, candidates[i])
    return [chosen[i] for i in sorted(chosen)]  # chronological order


def collect_user_turns(messages: Sequence[Message]) -> list[UserTurn]:
    """Every user turn of the session, in order, numbered from 1 (blank/non-message kinds skipped).

    Full text (bounded only by ``MAX_MESSAGE_CHARS``): redaction runs on it first, and
    :func:`budget_user_turns` cuts it down afterwards, so a secret is never half-visible.
    """
    turns = real_user_messages(messages)  # Hop's own bootstrap prompt is not a user turn
    return [
        UserTurn(turn=i, text=m.text.strip()[:MAX_MESSAGE_CHARS], timestamp=m.timestamp)
        for i, m in enumerate(turns, 1)
    ]


def _cut_turn(text: str, cap: int) -> str:
    """Cut ``text`` to about ``cap`` characters and say how much is missing."""
    if len(text) <= cap:
        return text
    return f"{text[:cap].rstrip()} … [truncated, {len(text) - cap} more characters]"


def budget_user_turns(turns: list[UserTurn], total_chars: int = USER_TOTAL_CHARS) -> list[UserTurn]:
    """Apply the per-turn cap and the total budget to the (already redacted) user turns.

    * every turn is cut to ``USER_TURN_CHARS`` with a visible ``[truncated, N more characters]``;
    * if all turns fit into ``total_chars`` they are all kept;
    * otherwise the **earliest** turn (the original task statement, at most half of the budget) is
      kept first, then the **most recent** turns going backwards while budget remains. The newest
      turn is always kept (clipped if needed); an older one that no longer fits is clipped while at
      least ``MIN_USER_PIECE`` characters are left, otherwise the walk stops.
      Dropped turns in the middle are not listed: the renderer reports the gap from the ``turn``
      numbers ("N user turns omitted").
    """
    cut = [
        UserTurn(turn=t.turn, text=_cut_turn(t.text, USER_TURN_CHARS), timestamp=t.timestamp)
        for t in turns
    ]
    if sum(len(t.text) for t in cut) <= total_chars:
        return cut
    # over budget: the task statement gets at most half of it, so the latest turn always fits too
    head = UserTurn(
        turn=turns[0].turn,
        text=_cut_turn(turns[0].text, min(USER_TURN_CHARS, max(MIN_USER_PIECE, total_chars // 2))),
        timestamp=turns[0].timestamp,
    )
    kept = {0: head}
    used = len(head.text)
    for i in range(len(cut) - 1, 0, -1):
        room = total_chars - used
        if room < MIN_USER_PIECE and i != len(cut) - 1:
            break  # the newest turn is always kept, older ones only while a useful amount remains
        room = max(room, MIN_USER_PIECE)
        t = cut[i]
        if len(t.text) > room:
            t = UserTurn(
                turn=t.turn, text=_cut_turn(turns[i].text, room - 40), timestamp=t.timestamp
            )
        kept[i] = t
        used += len(t.text)
    return [kept[i] for i in sorted(kept)]


# --------------------------------------------------------------------------- assembly


def _attach_session(
    pack: HandoffPack, session: Session, redactor: Redactor | None, refiner: Refiner | None
) -> None:
    pack.source_agent = session.agent
    pack.session_id = session.session_id
    facts = extract_facts(session)
    if refiner is not None:
        transcript = refiner_transcript(session, redactor.redact if redactor else str)
        facts, notes = refine_facts(facts, transcript, refiner)
        pack.warnings.extend(notes)
    pack.facts = facts
    pack.files_touched = list(session.files_touched)
    pack.last_test_run = last_test_run(session)
    pack.limit_event = session.limit_events[-1] if session.limit_events else None
    pack.warnings.extend(session.warnings)
    pack.recent_messages = select_tail(session.messages)
    pack.user_messages = collect_user_turns(session.messages)
    pack.latest_instruction = latest_instruction(
        pack.user_messages, skip_first=find_bootstrap(session.messages) is None
    )


def _attach_rerun(
    pack: HandoffPack, cwd: Path, rerun: bool | str | Sequence[str], timeout: float
) -> None:
    command = None if rerun is True else rerun
    fresh = rerun_tests(cwd, command, timeout=timeout)
    old = pack.last_test_run
    if old is not None:
        pack.warnings.append(
            f"session's own last test run (replaced by the fresh re-run): `{old.command}` -> "
            f"{old.summary or old.exit_code}"
        )
    pack.last_test_run = fresh


def _add_ground_truth_steps(pack: HandoffPack, cwd: Path) -> None:
    """Prepend/append next steps that follow from verified repo state, not from the narrative."""
    g = pack.git
    pre: list[str] = []
    post: list[str] = []
    if g.is_repo:
        op = g.operation
        if op:
            pre.append(
                f"A {op} is in progress in this repo: finish or abort it first (git status)."
            )
        conflicted = [s.path for s in g.status if s.state == "conflicted"]
        if conflicted:
            pre.append("Resolve merge conflicts in: " + ", ".join(sorted(set(conflicted))[:8]))
    t = pack.last_test_run
    if is_failing(t) and t is not None:
        what = t.summary or f"exit code {t.exit_code}"
        post.append(f"Make the failing tests pass: `{t.command}` ({what})")
    if g.is_repo and g.dirty:
        post.append("Review the uncommitted changes (`git diff HEAD`), then commit or continue.")
    seen = {
        _k(strip_superseded(s)) for s in pack.facts.next_steps
    }  # a labelled step is the same step
    merged = [s for s in pre if _k(s) not in seen] + pack.facts.next_steps
    merged += [s for s in post if _k(s) not in seen]
    pack.facts.next_steps = merged[:MAX_NEXT_STEPS]


def _k(s: str) -> str:
    return "".join(ch for ch in s.lower() if ch.isalnum())


def _priority_paths(pack: HandoffPack, cwd: Path) -> list[str]:
    """Session-edited files as paths relative to the git root (diff header form)."""
    root = pack.git.root
    out: list[str] = []
    for ft in pack.files_touched:
        if ft.action not in _WRITE_ACTIONS:
            continue
        p = Path(ft.path)
        full = p if p.is_absolute() else cwd / p
        try:
            out.append(Path(os.path.relpath(full, root or cwd)).as_posix())
        except ValueError:
            out.append(ft.path)
    return out


# --------------------------------------------------------------------------- size budget


def _fit(pack: HandoffPack, max_tokens: int, priority: list[str]) -> None:
    """Clip everything to its limit, then make the rendered pack fit ``max_tokens``."""
    clip_facts(pack.facts)
    _order_files(pack)
    for m in pack.recent_messages:
        m.text = _clip(m.text, TAIL_CHARS)
    user_total = USER_TOTAL_CHARS
    if max_tokens > 0:
        user_total = min(
            user_total, max(600, bytes_for_tokens(int(max_tokens * USER_BUDGET_SHARE)))
        )
    pack.user_messages = (
        budget_user_turns(pack.user_messages, user_total) if pack.user_messages else []
    )
    if pack.latest_instruction is not None:
        pack.latest_instruction.text = _cut_turn(pack.latest_instruction.text, USER_TURN_CHARS)
    if pack.last_test_run is not None:
        pack.last_test_run.output_tail = _clip_lines(pack.last_test_run.output_tail)
    full = pack.git.diff
    if max_tokens <= 0:
        sel = select_diff(full, HARD_DIFF_BYTES, priority)
        pack.git.diff, pack.git.diff_truncated = sel.diff, pack.git.diff_truncated or sel.truncated
        _record_withheld(pack, sel)
        return

    # 1) trim the conversation tail to ~20% of the budget, newest messages first
    budget_chars = bytes_for_tokens(int(max_tokens * 0.2))
    kept, used = [], 0
    for m in reversed(pack.recent_messages):
        room = budget_chars - used
        if room < 200 and kept:
            break
        m.text = _clip(m.text, max(200, min(len(m.text), room)))
        kept.append(m)
        used += len(m.text)
    pack.recent_messages = list(reversed(kept))

    # 2) whatever the budget leaves after the rest of the pack goes to the diff
    was_truncated = pack.git.diff_truncated
    if len(pack.git.recent_commits) > 5 and max_tokens < 4000:
        pack.git.recent_commits = pack.git.recent_commits[:5]
    pack.git.diff = ""
    base = estimate_tokens(render_markdown(pack))
    diff_bytes = bytes_for_tokens(max_tokens - base - 150)
    sel = None
    for _ in range(4):
        if diff_bytes < 300 or not full:
            pack.git.diff, pack.git.diff_truncated = "", was_truncated or bool(full)
            break
        sel = select_diff(full, diff_bytes, priority)
        pack.git.diff, pack.git.diff_truncated = sel.diff, was_truncated or sel.truncated
        over = estimate_tokens(render_markdown(pack)) - max_tokens
        if over <= 0:
            break
        diff_bytes -= bytes_for_tokens(over) + 200
    if full and pack.git.diff_truncated:
        if sel is not None:
            _record_withheld(pack, sel)
        elif not pack.git.diff:  # whole diff dropped: every file in it is withheld
            names = [diff_paths(h)[-1] for h, _ in split_diff(full) if diff_paths(h)]
            pack.git.withheld_paths = list(dict.fromkeys([*pack.git.withheld_paths, *names]))
    # 3) still too big (tiny budget): drop the conversation tail, then say so
    if estimate_tokens(render_markdown(pack)) > max_tokens and pack.recent_messages:
        pack.recent_messages = pack.recent_messages[-1:]
    if estimate_tokens(render_markdown(pack)) > max_tokens and len(pack.user_messages) > 2:
        pack.user_messages = [pack.user_messages[0], pack.user_messages[-1]]  # task + latest
    final = estimate_tokens(render_markdown(pack))
    if final > max_tokens * 1.1:
        pack.warnings.append(f"pack is ~{final} tokens, above the requested budget of {max_tokens}")


def _record_withheld(pack: HandoffPack, sel) -> None:
    """Files dropped from (or only partly in) the diff because of the size budget."""
    extra = [p for p in [*sel.omitted, *sel.cut] if p]
    pack.git.withheld_paths = list(dict.fromkeys([*pack.git.withheld_paths, *extra]))


def _clip(text: str, n: int) -> str:
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def _clip_lines(text: str, max_lines: int = 40, line_chars: int = 400) -> str:
    return "\n".join(_clip(ln, line_chars) for ln in text.splitlines()[-max_lines:])


def _order_files(pack: HandoffPack) -> None:
    """Edits first (most touched first), then unknown, then a short list of read-only files."""
    files = sorted(pack.files_touched, key=lambda f: (_FILE_ORDER.get(f.action, 1), -f.count))
    edited = [f for f in files if f.action != "read"]
    reads = [f for f in files if f.action == "read"]
    dropped = max(0, len(edited) - MAX_EDITED_FILES) + max(0, len(reads) - MAX_READ_FILES)
    pack.files_touched = edited[:MAX_EDITED_FILES] + reads[:MAX_READ_FILES]
    if dropped:
        pack.warnings.append(f"files_touched: {dropped} less relevant entries omitted")


MAX_PACK_SEQ = 10_000  # collisions tolerated for one stem before giving up


def _pack_stem() -> str:
    """``pack-20261208T093000-123456Z``: microsecond resolution, sorts chronologically."""
    t = now_utc()
    return f"pack-{t:%Y%m%dT%H%M%S}-{t.microsecond:06d}Z"


def _create_exclusive(path: Path) -> int:
    return os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)


def _reserve_pair(out_dir: Path, stem: str | None) -> tuple[Path, Path, int, int]:
    """Create ``<stem>.md`` and ``<stem>.json`` exclusively (``O_EXCL``) and return them open.

    An explicit ``stem`` that already exists (either file) is an error. A generated one gets a
    ``-2``, ``-3``... suffix until both names are free, so an existing pack is never overwritten
    and the two files of a pair always share one stem. Safe against concurrent writers.
    """
    explicit = stem is not None
    base = stem or _pack_stem()
    for seq in range(1, MAX_PACK_SEQ + 1):
        name = base if seq == 1 else f"{base}-{seq}"
        md, js = out_dir / f"{name}.md", out_dir / f"{name}.json"
        try:
            md_fd = _create_exclusive(md)
        except FileExistsError:
            if explicit:
                raise FileExistsError(f"refusing to overwrite existing pack file: {md}") from None
            continue
        try:
            js_fd = _create_exclusive(js)
        except FileExistsError:
            os.close(md_fd)
            md.unlink(missing_ok=True)  # only the file this call just created
            if explicit:
                raise FileExistsError(f"refusing to overwrite existing pack file: {js}") from None
            continue
        except BaseException:
            os.close(md_fd)
            md.unlink(missing_ok=True)
            raise
        return md, js, md_fd, js_fd
    raise FileExistsError(f"could not find a free pack name starting with {base!r} in {out_dir}")


def write_pack(pack: HandoffPack, out_dir: Path, *, stem: str | None = None) -> tuple[Path, Path]:
    """Write ``<stem>.md`` and ``<stem>.json`` into ``out_dir``; return both paths.

    Never overwrites: files are created exclusively. The default stem has microsecond resolution
    and a ``-N`` sequence number is appended on a collision; an explicit ``stem`` that exists
    raises :class:`FileExistsError`. Both files of the pair always carry the same stem.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    ignore = out_dir / ".gitignore"
    if not ignore.exists():  # self-ignoring dir: packs may hold proprietary diffs, never commit
        ignore.write_text("*\n", encoding="utf-8")
    md_text = render_markdown(pack)
    js_text = json.dumps(pack.to_dict(), indent=2, ensure_ascii=False) + "\n"
    md, js, md_fd, js_fd = _reserve_pair(out_dir, stem)
    try:
        with os.fdopen(md_fd, "w", encoding="utf-8") as f:
            f.write(md_text)
        with os.fdopen(js_fd, "w", encoding="utf-8") as f:
            f.write(js_text)
    except BaseException:
        md.unlink(missing_ok=True)  # both were created by this call: leave no half pair behind
        js.unlink(missing_ok=True)
        raise
    return md, js
