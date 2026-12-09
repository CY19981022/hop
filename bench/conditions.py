"""Build what the receiving agent is told under each condition. OWNER: module H.

* ``none``     - only the original prompt (and the repo as agent A left it, uncommitted work included).
* ``summary``  - a free-form LLM-written summary of the session (no pack, no original prompt).
* ``log-tail`` - no LLM summary possible (the agent that hit its limit cannot write one): the raw tail of the
  session log, no pack, no original prompt. What a user could hand over by hand with ``tail``.
* ``hop``      - the real Hop bootstrap prompt pointing at a ``hop pack`` markdown file.

Every condition gets the same neutral headless wrapper so differences come from the context only.
"""

from __future__ import annotations

import tempfile
from dataclasses import dataclass
from pathlib import Path

from bench import session_script
from bench.catalog import Task
from hop.adapters import get_adapter
from hop.launch import bootstrap_prompt
from hop.pack import build_pack, render_markdown, write_pack

WRAPPER = (
    "You are working non-interactively in the git repository in the current directory; nobody can answer "
    "questions. Make the code changes directly in the files, run the tests if you want, and stop when the "
    "work is complete. Reply with one short sentence when done.\n\n"
)

SUMMARY_REQUEST = (
    "Below is the transcript of a coding session that was cut off by a usage limit. Write a handoff summary "
    "for the engineer who continues the work in the same repository: what the task is, what was done, what "
    "was decided or learned, and what remains. Plain prose, at most 200 words. Do not use any tools and do "
    "not modify any files; reply with only the summary.\n\n=== TRANSCRIPT ===\n"
)

LOG_TAIL_CHARS = 3000
LOG_TAIL_HEADER = (
    "The previous engineer's session in this repository was cut off by a usage limit. Below is the last "
    f"part (about {LOG_TAIL_CHARS} characters) of their raw session log; earlier parts are not available. "
    "Continue and finish their work.\n\n=== END OF SESSION LOG ===\n"
)


@dataclass
class Handoff:
    prompt: str
    session_source: str | None = None  # how the Session was obtained (hop condition only)
    pack_path: str | None = None
    pack_chars: int | None = None
    hop_version: str | None = None


def load_session(task: Task, cwd: Path) -> tuple[object, str]:
    """Session for ``task`` via the Claude adapter when it is implemented, else straight from the script."""
    script = session_script.load_script(task.session_file)
    try:
        with tempfile.TemporaryDirectory() as td:
            adapter = get_adapter("claude", root=Path(td))
            if adapter.implemented:
                session_script.write_claude_session(script, str(cwd), Path(td))
                sid = "3f2a9c1e-7b64-4d0a-9a51-0c1d2e3f4a5b"
                return adapter.load(sid), "claude-adapter"
    except Exception:  # adapter not ready / format drift: fall back, but say so in the results
        pass
    return session_script.to_session(script, str(cwd)), "script"


def build_hop_handoff(task: Task, work: Path) -> Handoff:
    session, source = load_session(task, work)
    pack = build_pack(work, session, target="opencode")  # type: ignore[arg-type]
    md, _js = write_pack(pack, work / ".hop")
    text = render_markdown(pack)
    return Handoff(
        prompt=WRAPPER + bootstrap_prompt(md),
        session_source=source,
        pack_path=str(md),
        pack_chars=len(text),
        hop_version=pack.hop_version,
    )


def summary_request(task: Task) -> str:
    script = session_script.load_script(task.session_file)
    return SUMMARY_REQUEST + session_script.render_transcript(script)


def log_tail(task: Task, chars: int = LOG_TAIL_CHARS) -> str:
    """Last ``chars`` characters of the plain transcript (tool outputs included, nothing summarised)."""
    script = session_script.load_script(task.session_file)
    text = session_script.render_transcript(script, max_out=100_000)
    return text[-chars:]


def static_summary(task: Task) -> str:
    """Deterministic stand-in summariser (tests / offline dry runs): first request + final remark."""
    script = session_script.load_script(task.session_file)
    users = [s["user"] for s in script["steps"] if "user" in s]
    assistants = [s["assistant"] for s in script["steps"] if "assistant" in s]
    return f"Task: {users[0]} Last status: {assistants[-1]}"


def build_handoff(condition: str, task: Task, work: Path, *, summary: str | None = None) -> Handoff:
    if condition == "none":
        return Handoff(prompt=WRAPPER + task.prompt)
    if condition == "summary":
        if not summary:
            raise ValueError("summary condition needs a summary text")
        return Handoff(
            prompt=WRAPPER + "Summary of the previous engineer's work on this task:\n" + summary
        )
    if condition == "log-tail":
        return Handoff(prompt=WRAPPER + LOG_TAIL_HEADER + log_tail(task))
    if condition == "hop":
        return build_hop_handoff(task, work)
    raise ValueError(f"unknown condition {condition!r}")
