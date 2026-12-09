"""Claude Code tool-call analysis: files touched, test runs. OWNER: module B.

Pure helpers (no I/O). They understand Claude Code's tool vocabulary (``Read``/``Edit``/``MultiEdit``/
``Write``/``NotebookEdit``/``Bash``) and common test runners, and turn tool calls into the shared
``FileTouch`` / ``TestRun`` model.
"""

from __future__ import annotations

import posixpath
import re
import shlex

from hop.model import FileAction, FileTouch, TestRun, ToolCall

MAX_RESULT_CHARS = 20_000
_TAIL_LINES = 40

# --------------------------------------------------------------------------- text helpers


def truncate_text(text: str, limit: int = MAX_RESULT_CHARS) -> str:
    """Keep head + tail of ``text`` so the result is at most ``limit`` chars."""
    if len(text) <= limit:
        return text
    marker = f"\n…[truncated {len(text) - limit + 40} chars]…\n"
    keep = limit - len(marker)
    head = keep // 3
    tail = keep - head
    return text[:head] + marker + text[len(text) - tail :]


def relativize(path: str, cwd: str | None) -> str:
    """Repo-relative POSIX path when ``path`` is under ``cwd``; otherwise the cleaned path."""
    if not path:
        return path
    p = posixpath.normpath(path) if path.startswith("/") else path
    if p.startswith("./"):
        p = p[2:]
    if cwd and p.startswith("/"):
        base = posixpath.normpath(cwd)
        if p == base:
            return "."
        if p.startswith(base.rstrip("/") + "/"):
            return p[len(base.rstrip("/")) + 1 :]
    return p


# --------------------------------------------------------------------------- shell tokenising

_OP_CHARS = set(";&|()")
_HEREDOC = re.compile(r"(<<-?\s*['\"]?(\w+)['\"]?[^\n]*)\n.*?\n[ \t]*\2[ \t]*(?=\n|$)", re.S)
_WRAPPERS = {"sudo", "time", "command", "nohup", "nice", "env", "exec", "builtin", "stdbuf"}
_RUNNERS = {"uv", "poetry", "pipenv", "pdm", "hatch", "rye", "conda", "pipx"}
_RUNNER_VALUE_OPTS = {
    "--with", "--with-editable", "--with-requirements", "--python", "-p", "--project", "--directory",
    "--extra", "--group", "--package", "--env-file", "--no-extra", "-w", "--from", "--spec",
}  # fmt: skip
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
    """(program basename, args) after env assignments, ``sudo``/``uv run``/``python -m`` wrappers."""
    toks = list(seg)
    while toks:
        t = toks[0]
        base = posixpath.basename(t)
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", t) or base in _WRAPPERS:
            toks.pop(0)
        elif base in _RUNNERS and len(toks) > 1 and toks[1] in ("run", "exec"):
            toks = toks[2:]
            while toks and toks[0].startswith("-") and toks[0] != "-m":
                toks = toks[2:] if toks[0] in _RUNNER_VALUE_OPTS else toks[1:]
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
    "unittest", "nose2", "pytest-xdist", "ava",
}  # fmt: skip


def _first_positional(args: list[str]) -> tuple[str | None, list[str]]:
    for i, a in enumerate(args):
        if not a.startswith("-") and not a.startswith("+"):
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
_EXIT_HEADER = re.compile(r"^Exit code (\d+)\s*\n?")


def _count(s: str, word: str) -> int | None:
    m = re.search(rf"(\d+) {word}", s)
    return int(m.group(1)) if m else None


def parse_test_output(output: str) -> tuple[int | None, int | None, str]:
    """Best-effort ``(passed, failed, one_line_summary)`` from runner output."""
    lines = [ln.rstrip() for ln in output.splitlines()]
    for ln in reversed(lines):  # pytest (also -q)
        m = _PYTEST_SUMMARY.search(ln)
        if m:
            s = m.group(1)
            failed = (_count(s, "failed") or 0) + (_count(s, r"errors?") or 0)
            return _count(s, "passed") or 0, failed, s
    for rx in (_JEST, _VITEST):  # jest / vitest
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


def build_test_run(call: ToolCall) -> TestRun | None:
    """A ``TestRun`` for a Bash call that ran a test runner, else ``None``."""
    cmd = call.arguments.get("command")
    if call.name != "Bash" or not isinstance(cmd, str) or not is_test_command(cmd):
        return None
    out = call.result or ""
    passed: int | None = None
    failed: int | None = None
    summary = ""
    if out:
        passed, failed, summary = parse_test_output(_EXIT_HEADER.sub("", out))
    exit_code = call.exit_code
    if failed and exit_code in (0, None) and call.result is not None:
        exit_code = 1  # the output reports failures even if the wrapper said 0
    tail = "\n".join(out.splitlines()[-_TAIL_LINES:])
    return TestRun(
        command=cmd.strip(),
        exit_code=exit_code,
        passed=passed,
        failed=failed,
        summary=summary,
        output_tail=tail,
        timestamp=call.timestamp,
        source="session",
    )


# --------------------------------------------------------------------------- files touched

_EDIT_TOOLS = {"Edit": "edit", "MultiEdit": "edit", "NotebookEdit": "edit"}
_PATH_KEYS = ("file_path", "notebook_path", "path")


def _tool_path(args: dict) -> str | None:
    for k in _PATH_KEYS:
        v = args.get(k)
        if isinstance(v, str) and v:
            return v
    return None


def _is_path_arg(a: str) -> bool:
    return bool(a) and not a.startswith("-") and "$" not in a and "*" not in a and a != "--"


def bash_file_effects(command: str) -> list[tuple[str, FileAction]]:
    """File effects that are *evident* from a shell command (rm / mv / touch / sed -i / > file)."""
    effects: list[tuple[str, FileAction]] = []
    for seg in _segments(command):
        # redirections: `> f`, `>> f` (not `>&2`, not /dev/*)
        for i, t in enumerate(seg[:-1]):
            if (
                t in (">", ">>", ">|")
                and _is_path_arg(seg[i + 1])
                and not seg[i + 1].startswith("/dev/")
            ):
                effects.append((seg[i + 1], "edit"))
        prog, args = _program([t for t in seg if t not in (">", ">>", ">|", "<")])
        if prog == "git" and args and args[0] in ("rm", "mv"):
            prog, args = args[0], args[1:]
        paths = [a for a in args if _is_path_arg(a)]
        # drop redirection targets already consumed
        redirected = {p for p, _ in effects}
        paths = [p for p in paths if p not in redirected]
        if prog == "rm":
            effects += [(p, "delete") for p in paths]
        elif prog == "mv" and len(paths) >= 2:
            effects.append((paths[-1], "rename"))
        elif prog == "touch":
            effects += [(p, "create") for p in paths]
        elif prog == "sed" and any(a == "-i" or a.startswith(("-i", "--in-place")) for a in args):
            # sed -i [-e] 'script' file...  -> files are the trailing args that look like paths
            files = [a for a in paths if "/" in a or "." in posixpath.basename(a)]
            effects += [(p, "edit") for p in files[-1:]] if files else []
    return effects


def collect_file_touches(
    calls: list[ToolCall], write_kinds: dict[str, str], cwd: str | None
) -> list[FileTouch]:
    """Aggregate file effects of all tool calls (order of first appearance, counts merged)."""
    touches: dict[tuple[str, str], FileTouch] = {}

    def add(path: str, action: FileAction) -> None:
        rel = relativize(path, cwd)
        key = (rel, action)
        if key in touches:
            touches[key].count += 1
        else:
            touches[key] = FileTouch(path=rel, action=action, count=1)

    for c in calls:
        if c.is_error:
            continue
        if c.name == "Read":
            if p := _tool_path(c.arguments):
                add(p, "read")
        elif c.name in _EDIT_TOOLS:
            if p := _tool_path(c.arguments):
                add(p, "edit")
        elif c.name == "Write":
            if p := _tool_path(c.arguments):
                add(p, "edit" if write_kinds.get(c.id) == "update" else "create")
        elif c.name == "Bash" and isinstance(c.arguments.get("command"), str):
            for p, action in bash_file_effects(c.arguments["command"]):
                add(p, action)
    return list(touches.values())
