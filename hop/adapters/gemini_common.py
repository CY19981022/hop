"""Helpers shared by the Gemini CLI and OpenCode adapters. OWNER: module D.

Pure functions (no I/O): text truncation, repo-relative paths, timestamp formatting, shell-command
analysis (test runners, evident file effects), test-output parsing and retry-delay parsing.
They only know *generic* shell/test vocabulary; each adapter maps its own tool names itself.
"""

from __future__ import annotations

import posixpath
import re
import shlex
from datetime import datetime, timedelta, timezone

from hop.model import FileAction, FileTouch, TestRun

MAX_RESULT_CHARS = 20_000
_TAIL_LINES = 40


# --------------------------------------------------------------------------- text / time


def truncate_text(text: str, limit: int = MAX_RESULT_CHARS) -> str:
    """Keep head and tail of ``text`` so the result is at most ``limit`` chars."""
    if len(text) <= limit:
        return text
    marker = f"\n...[truncated {len(text) - limit + 40} chars]...\n"
    keep = max(limit - len(marker), 0)
    head = keep // 3
    tail = keep - head
    return text[:head] + marker + (text[len(text) - tail :] if tail else "")


def relativize(path: str, cwd: str | None) -> str:
    """Repo-relative POSIX path when ``path`` lies under ``cwd``; otherwise the cleaned path."""
    if not path:
        return path
    p = posixpath.normpath(path) if path.startswith("/") else path
    if p.startswith("./"):
        p = p[2:]
    if cwd and p.startswith("/"):
        base = posixpath.normpath(cwd).rstrip("/")
        if p == base:
            return "."
        if p.startswith(base + "/"):
            return p[len(base) + 1 :]
    return p


def iso_from_ms(ms: object) -> str | None:
    """Unix milliseconds -> RFC 3339 UTC (``2026-12-07T01:14:22.000Z``); ``None`` if unusable."""
    if isinstance(ms, bool) or not isinstance(ms, (int, float)):
        return None
    try:
        dt = datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def parse_iso(ts: str | None) -> datetime | None:
    """Parse an RFC 3339 timestamp (``Z`` or offset) into an aware datetime."""
    if not isinstance(ts, str) or not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def format_iso(dt: datetime) -> str:
    dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


_DELAY = re.compile(
    r"(?:reset(?:s)?|retry|try again|available)\s*(?:after|in|within)?\s*"
    r"(?:(\d+(?:\.\d+)?)\s*h(?:ours?|rs?)?)?\s*"
    r"(?:(\d+(?:\.\d+)?)\s*m(?:in(?:ute)?s?)?)?\s*"
    r"(?:(\d+(?:\.\d+)?)\s*s(?:ec(?:ond)?s?)?)?(?![a-z])",
    re.I,
)


def parse_retry_delay(text: str) -> timedelta | None:
    """``... quota will reset after 3h12m5s`` / ``retry in 41.2s`` -> timedelta (else ``None``)."""
    for m in _DELAY.finditer(text or ""):
        if any(m.groups()):
            h, mi, s = (float(g) if g else 0.0 for g in m.groups())
            return timedelta(hours=h, minutes=mi, seconds=s)
    return None


def resets_at_from(text: str, base_ts: str | None) -> str | None:
    """RFC 3339 reset time = ``base_ts`` + the delay mentioned in ``text``."""
    delta = parse_retry_delay(text)
    base = parse_iso(base_ts)
    if delta is None or base is None:
        return None
    return format_iso(base + delta)


# --------------------------------------------------------------------------- shell tokenising

_OP_CHARS = set(";&|()")
_HEREDOC = re.compile(r"(<<-?\s*['\"]?(\w+)['\"]?[^\n]*)\n.*?\n[ \t]*\2[ \t]*(?=\n|$)", re.S)
_WRAPPERS = {"sudo", "time", "command", "nohup", "nice", "env", "exec", "builtin", "stdbuf"}
_RUNNERS = {"uv", "poetry", "pipenv", "pdm", "hatch", "rye", "conda", "pipx"}
_PY = {"python", "python3", "py", "python2"}


def _tokens(command: str) -> list[str]:
    command = _HEREDOC.sub(r"\1", command).replace("\\\n", " ")
    out: list[str] = []
    for line in command.splitlines():
        try:
            lex = shlex.shlex(line, posix=True, punctuation_chars=True)
            lex.whitespace_split = True
            lex.commenters = "#"
            toks = list(lex)
        except ValueError:
            toks = line.split()
        out.extend(toks)
        out.append(";")
    return out


def _segments(command: str) -> list[list[str]]:
    segs: list[list[str]] = []
    cur: list[str] = []
    for t in _tokens(command):
        if t and set(t) <= _OP_CHARS:
            if cur:
                segs.append(cur)
            cur = []
        else:
            cur.append(t)
    if cur:
        segs.append(cur)
    return segs


def _program(seg: list[str]) -> tuple[str, list[str]]:
    """(program basename, args) after env assignments and ``sudo`` / ``uv run`` / ``python -m``."""
    toks = list(seg)
    while toks:
        t = toks[0]
        base = posixpath.basename(t)
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", t) or base in _WRAPPERS:
            toks.pop(0)
        elif base in _RUNNERS and len(toks) > 1 and toks[1] in ("run", "exec"):
            toks = toks[2:]
            while toks and toks[0].startswith("-") and toks[0] != "-m":
                toks.pop(0)
        elif base in _PY and len(toks) > 2 and toks[1] == "-m":
            toks = toks[2:]
            return posixpath.basename(toks[0]), toks[1:]
        else:
            break
    if not toks:
        return "", []
    return posixpath.basename(toks[0]), toks[1:]


# --------------------------------------------------------------------------- test commands

_BARE_RUNNERS = {
    "pytest", "py.test", "tox", "nox", "jest", "vitest", "mocha", "rspec", "phpunit", "ctest",
    "unittest", "nose2", "ava",
}  # fmt: skip


def _first_positional(args: list[str]) -> tuple[str | None, list[str]]:
    for i, a in enumerate(args):
        if not a.startswith(("-", "+")):
            return a, args[i + 1 :]
    return None, []


def _is_test_segment(seg: list[str]) -> bool:
    prog, args = _program(seg)
    if not prog:
        return False
    if prog in _BARE_RUNNERS:
        return True
    sub, rest = _first_positional(args)
    if prog in ("npm", "pnpm", "yarn", "bun"):
        if sub in ("test", "t", "tst"):
            return True
        if sub in ("run", "run-script") and rest:
            return rest[0] == "test" or rest[0].startswith(("test:", "test-"))
        return bool(sub) and sub.startswith("test:")
    if prog in ("npx", "pnpx", "bunx"):
        return bool(sub) and posixpath.basename(sub) in {"jest", "vitest", "mocha", "ava"}
    if prog == "cargo":
        return sub in ("test", "nextest", "t")
    if prog == "go":
        return sub == "test"
    if prog in ("mvn", "mvnw", "gradle", "gradlew"):
        return any(a in ("test", "verify", "check", "integrationTest") for a in args)
    if prog in ("dotnet", "deno", "swift", "mix", "flutter", "dart"):
        return sub == "test"
    if prog in ("make", "just", "task", "rake"):
        return sub in ("test", "tests", "check", "spec")
    return False


def is_test_command(command: str) -> bool:
    """True when any pipeline stage of ``command`` runs a known test runner."""
    return any(_is_test_segment(s) for s in _segments(command))


# --------------------------------------------------------------------------- test output

_PYTEST_SUMMARY = re.compile(
    r"(\d+ (?:failed|passed|errors?|skipped|xfailed|xpassed|deselected|warnings?|rerun)"
    r"(?:, \d+ [a-z]+)* in [\d.:]+s?(?: \([\d:]+\))?|no tests ran in [\d.:]+s?)"
)
_JEST = re.compile(r"^\s*Tests:\s+(.*?)\s*$", re.M)
_VITEST = re.compile(r"^\s*Tests\s{2,}(.*?)\s*$", re.M)
_CARGO = re.compile(r"test result: (?:ok|FAILED)\. (\d+) passed; (\d+) failed")


def _count(s: str, word: str) -> int | None:
    m = re.search(rf"(\d+) {word}", s)
    return int(m.group(1)) if m else None


def parse_test_output(output: str) -> tuple[int | None, int | None, str]:
    """Best-effort ``(passed, failed, one_line_summary)`` from test-runner output."""
    lines = [ln.rstrip() for ln in output.splitlines()]
    for ln in reversed(lines):  # pytest (also -q)
        m = _PYTEST_SUMMARY.search(ln)
        if m:
            s = m.group(1)
            failed = (_count(s, "failed") or 0) + (_count(s, r"errors?") or 0)
            return _count(s, "passed") or 0, failed, s
    for rx in (_JEST, _VITEST):
        ms = rx.findall(output)
        if ms:
            s = ms[-1]
            return _count(s, "passed") or 0, _count(s, "failed") or 0, s
    cargo = _CARGO.findall(output)
    if cargo:
        passed = sum(int(p) for p, _ in cargo)
        failed = sum(int(f) for _, f in cargo)
        return passed, failed, f"{passed} passed; {failed} failed"
    go_fail = sum(1 for ln in lines if ln.lstrip().startswith("--- FAIL:"))
    go_ok = sum(1 for ln in lines if ln.startswith("ok ") or ln.lstrip().startswith("--- PASS:"))
    if go_fail or go_ok:
        return go_ok, go_fail, f"{go_ok} ok, {go_fail} failed"
    tail = next((ln.strip() for ln in reversed(lines) if ln.strip()), "")
    return None, None, tail[:200]


def build_test_run(
    command: str, output: str | None, exit_code: int | None, timestamp: str | None
) -> TestRun | None:
    """A ``TestRun`` if ``command`` runs a test runner, else ``None``."""
    if not command or not is_test_command(command):
        return None
    out = output or ""
    passed, failed, summary = parse_test_output(out) if out else (None, None, "")
    if failed and exit_code in (0, None) and output is not None:
        exit_code = 1  # the output reports failures even if the wrapper said 0
    return TestRun(
        command=command.strip(),
        exit_code=exit_code,
        passed=passed,
        failed=failed,
        summary=summary,
        output_tail="\n".join(out.splitlines()[-_TAIL_LINES:]),
        timestamp=timestamp,
        source="session",
    )


# --------------------------------------------------------------------------- files touched


def _is_path_arg(a: str) -> bool:
    return bool(a) and not a.startswith("-") and "$" not in a and "*" not in a and a != "--"


def bash_file_effects(command: str) -> list[tuple[str, FileAction]]:
    """File effects that are *evident* from a shell command (rm / mv / touch / sed -i / > file)."""
    effects: list[tuple[str, FileAction]] = []
    for seg in _segments(command):
        for i, t in enumerate(seg[:-1]):
            nxt = seg[i + 1]
            if t in (">", ">>", ">|") and _is_path_arg(nxt) and not nxt.startswith("/dev/"):
                effects.append((nxt, "edit"))
        prog, args = _program([t for t in seg if t not in (">", ">>", ">|", "<")])
        if prog == "git" and args and args[0] in ("rm", "mv"):
            prog, args = args[0], args[1:]
        redirected = {p for p, _ in effects}
        paths = [a for a in args if _is_path_arg(a) and a not in redirected]
        if prog == "rm":
            effects += [(p, "delete") for p in paths]
        elif prog == "mv" and len(paths) >= 2:
            effects.append((paths[-1], "rename"))
        elif prog == "touch":
            effects += [(p, "create") for p in paths]
        elif prog == "sed" and any(a == "-i" or a.startswith(("-i", "--in-place")) for a in args):
            files = [a for a in paths if "/" in a or "." in posixpath.basename(a)]
            effects += [(p, "edit") for p in files[-1:]]
    return effects


class TouchCollector:
    """Aggregate file effects (order of first appearance; identical path+action merge counts)."""

    def __init__(self, cwd: str | None) -> None:
        self._cwd = cwd
        self._touches: dict[tuple[str, str], FileTouch] = {}

    def add(self, path: str, action: FileAction) -> None:
        if not path:
            return
        rel = relativize(path, self._cwd)
        key = (rel, action)
        if key in self._touches:
            self._touches[key].count += 1
        else:
            self._touches[key] = FileTouch(path=rel, action=action, count=1)

    def add_shell(self, command: str) -> None:
        for p, action in bash_file_effects(command):
            self.add(p, action)

    def result(self) -> list[FileTouch]:
        return list(self._touches.values())
