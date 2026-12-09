"""Codex CLI tool-call helpers (shell commands, apply_patch, test detection). OWNER: module C.

Pure functions only: no I/O, no registry side effects.  They know Codex's tool vocabulary
(``shell``, ``exec_command``, ``shell_command``, ``local_shell_call``, ``apply_patch``) and turn
it into the normalised pieces the model wants (command text, FileTouch, TestRun fields).
"""

from __future__ import annotations

import json
import posixpath
import re
import shlex
from typing import Any

MAX_RESULT_CHARS = 20_000
_SHELL_WRAPPERS = {"bash", "sh", "zsh", "dash", "fish"}

# ------------------------------------------------------------------------------ text helpers


def truncate_result(text: str, limit: int = MAX_RESULT_CHARS) -> str:
    """Keep the *tail* (test summaries live there) and stay within ``limit`` chars in total."""
    if len(text) <= limit:
        return text
    keep = limit - 60  # room for the marker line (< 60 chars for any realistic size)
    return f"[... {len(text) - keep} chars truncated ...]\n" + text[-keep:]


def rel_path(path: str, cwd: str | None) -> str:
    """Repo-relative POSIX path when ``path`` is under ``cwd``; otherwise normalised as given."""
    if not path:
        return path
    p = posixpath.normpath(path)
    if cwd and p.startswith("/"):
        base = posixpath.normpath(cwd)
        if p == base:
            return "."
        if p.startswith(base.rstrip("/") + "/"):
            return p[len(base.rstrip("/")) + 1 :]
    return p


# ------------------------------------------------------------------------------ shell commands


def command_text(args: dict[str, Any]) -> str | None:
    """Best-effort shell command string from a tool call's (parsed) arguments."""
    for key in ("cmd", "command"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
        if isinstance(val, list) and val and all(isinstance(x, str) for x in val):
            return argv_to_text(val)
    action = args.get("action")  # local_shell_call
    if isinstance(action, dict):
        return command_text(action)
    return None


def argv_to_text(argv: list[str]) -> str:
    """``["bash","-lc","pytest -x"]`` -> ``pytest -x``; other argv -> shell-quoted join."""
    if (
        len(argv) >= 3
        and argv[0].rsplit("/", 1)[-1] in _SHELL_WRAPPERS
        and argv[1]
        in (
            "-c",
            "-lc",
            "-cl",
            "-ic",
            "-l",
        )
    ):
        return argv[-1]
    return shlex.join(argv)


def _tokens(cmd: str) -> list[str]:
    try:
        lex = shlex.shlex(cmd, posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        return list(lex)
    except ValueError:
        return cmd.split()


def _segments(cmd: str) -> list[list[str]]:
    """Split a command line into simple commands; keeps only the head of each pipeline."""
    segs: list[list[str]] = []
    cur: list[str] = []
    piped = False
    for tok in _tokens(cmd):
        if tok in ("&&", "||", ";", "&", "\n", ";;"):
            if cur:
                segs.append(cur)
            cur, piped = [], False
        elif tok in ("|", "|&"):
            piped = True
        elif not piped:
            cur.append(tok)
    if cur:
        segs.append(cur)
    return segs


_ENV_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def _strip_prefix(words: list[str]) -> list[str]:
    """Drop env assignments and runner wrappers (``uv run``, ``timeout 60``, ``.venv/bin/``)."""
    w = list(words)
    changed = True
    while w and changed:
        changed = False
        if _ENV_ASSIGN.match(w[0]) or w[0] in ("time", "sudo", "nice", "command", "exec"):
            w, changed = w[1:], True
        elif (w[0] == "timeout" and len(w) > 2) or (
            w[0] in ("uv", "poetry", "pipenv", "pdm", "hatch", "rye")
            and len(w) > 1
            and w[1] == "run"
        ):
            w, changed = w[2:], True
        elif w[0] == "npx" and len(w) > 1:
            w, changed = w[1:], True
    if w:
        w[0] = w[0].rsplit("/", 1)[-1]
    return w


_TEST_PROGS = {"pytest", "py.test", "tox", "nox", "jest", "vitest", "rspec", "phpunit", "ctest"}


def is_test_command(cmd: str) -> bool:
    for seg in _segments(cmd):
        w = _strip_prefix(seg)
        if not w:
            continue
        prog, rest = w[0], w[1:]
        if prog in _TEST_PROGS:
            return True
        if (
            prog.startswith("python")
            and len(rest) >= 2
            and rest[0] == "-m"
            and rest[1] in ("pytest", "unittest", "tox", "nox")
        ):
            return True
        if (
            prog in ("npm", "yarn", "pnpm", "bun")
            and rest
            and (
                rest[0] in ("test", "t")
                or (rest[0] == "run" and len(rest) > 1 and "test" in rest[1])
            )
        ):
            return True
        if prog in ("cargo", "go", "swift", "dotnet", "mix", "deno", "zig") and rest[:1] == [
            "test"
        ]:
            return True
        if prog == "cargo" and rest[:1] == ["nextest"]:
            return True
        if prog in ("mvn", "gradle", "gradlew", "make", "ninja") and any(
            r in ("test", "check", "verify") for r in rest
        ):
            return True
    return False


_READ_PROGS = {"cat", "head", "tail", "nl", "bat", "less", "more"}


def shell_reads(cmd: str) -> list[str]:
    """Files a simple shell command *reads* (cat/head/tail/nl/bat/less, ``sed -n``)."""
    out: list[str] = []
    for seg in _segments(cmd):
        w = _strip_prefix(seg)
        if not w:
            continue
        prog, args = w[0], w[1:]
        if prog == "sed" and "-n" in args:
            pos = [a for a in args if not a.startswith("-")]
            cands = pos[1:]  # first positional is the script
        elif prog in _READ_PROGS:
            cands = [a for a in args if not a.startswith("-") and not a.isdigit()]
        else:
            continue
        out.extend(c for c in cands if not c.startswith(("<", ">")) and "=" not in c[:2])
    return out


# ------------------------------------------------------------------------------ apply_patch

_PATCH_OPS = (
    ("*** Add File:", "create"),
    ("*** Update File:", "edit"),
    ("*** Delete File:", "delete"),
)


def parse_patch(patch: str) -> list[tuple[str, str]]:
    """``[(path, action)]`` from a V4A ``apply_patch`` body (Move-to becomes a rename of the target)."""
    out: list[tuple[str, str]] = []
    for raw in patch.splitlines():
        line = raw.strip()
        for prefix, action in _PATCH_OPS:
            if line.startswith(prefix):
                out.append((line[len(prefix) :].strip(), action))
                break
        else:
            if line.startswith("*** Move to:") and out:
                out[-1] = (line[len("*** Move to:") :].strip(), "rename")
    return [(p, a) for p, a in out if p]


_CHANGE_ACTIONS = {
    "add": "create",
    "create": "create",
    "update": "edit",
    "modify": "edit",
    "delete": "delete",
    "remove": "delete",
}


def parse_changes(changes: Any) -> list[tuple[str, str]]:
    """``[(path, action)]`` from ``patch_apply_end.changes`` (path -> {type, move_path, ...})."""
    out: list[tuple[str, str]] = []
    if not isinstance(changes, dict):
        return out
    for path, info in changes.items():
        info = info if isinstance(info, dict) else {}
        action = _CHANGE_ACTIONS.get(str(info.get("type", "")).lower(), "edit")
        move = info.get("move_path")
        if isinstance(move, str) and move:
            out.append((move, "rename"))
        else:
            out.append((str(path), action))
    return out


# ------------------------------------------------------------------------------ tool outputs

_EXIT_PATTERNS = (
    re.compile(r"Process exited with code (-?\d+)"),
    re.compile(r"^Exit code: (-?\d+)", re.M),
    re.compile(r"exit code[: ]+(-?\d+)", re.I),
)


def decode_output(raw: Any) -> tuple[str, int | None]:
    """Normalise a ``*_call_output.output`` value to ``(text, exit_code)``.

    Handles the older JSON-string form ``{"output": ..., "metadata": {"exit_code": n}}``, plain
    strings (``Process exited with code n`` header in newer builds), and content-part arrays.
    """
    exit_code: int | None = None
    text = ""
    if isinstance(raw, str):
        text = raw
        stripped = raw.lstrip()
        if stripped.startswith("{") and '"output"' in stripped[:200]:
            try:
                obj = json.loads(raw)
            except ValueError:
                obj = None
            if isinstance(obj, dict) and "output" in obj:
                text = _as_text(obj.get("output"))
                meta = obj.get("metadata")
                if isinstance(meta, dict) and isinstance(meta.get("exit_code"), int):
                    exit_code = meta["exit_code"]
    else:
        text = _as_text(raw)
    if exit_code is None:
        for pat in _EXIT_PATTERNS:
            m = pat.search(text[:2000])
            if m:
                exit_code = int(m.group(1))
                break
    return text, exit_code


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts = []
        for item in value:
            if isinstance(item, dict):
                t = item.get("text")
                parts.append(t if isinstance(t, str) else json.dumps(item, ensure_ascii=False))
            else:
                parts.append(str(item))
        return "\n".join(parts)
    if isinstance(value, dict):
        t = value.get("text") or value.get("content")
        return t if isinstance(t, str) else json.dumps(value, ensure_ascii=False)
    return str(value)


# ------------------------------------------------------------------------------ test results

_PYTEST_PART = re.compile(r"(\d+) (passed|failed|errors?|skipped|xfailed|xpassed|deselected)")
_PYTEST_LINE = re.compile(r"^=*\s*((?:\d+ \w+(?:, )?)+)\s+in\s+[\d.]+s")
_JEST_LINE = re.compile(r"^Tests:\s+(.*)$")
_CARGO_LINE = re.compile(r"test result: (\w+)\. (\d+) passed; (\d+) failed")
_GO_LINE = re.compile(r"^(ok|FAIL|---\s+FAIL)\b")
_UNITTEST_RAN = re.compile(r"^Ran (\d+) tests? in")


def summarize_test_output(text: str) -> tuple[str, int | None, int | None]:
    """``(one-line summary, passed, failed)`` from the tail of a test run (``None`` if unknown)."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    for ln in reversed(lines[-80:]):
        m = _PYTEST_LINE.match(ln)
        if m:
            parts = {
                k.rstrip("s") if k.startswith("error") else k: int(n)
                for n, k in _PYTEST_PART.findall(m.group(1))
            }
            failed = parts.get("failed", 0) + parts.get("error", 0)
            return m.group(0).strip("= ").strip(), parts.get("passed", 0), failed
        m = _JEST_LINE.match(ln)
        if m:
            nums = {k: int(n) for n, k in re.findall(r"(\d+) (passed|failed)", m.group(1))}
            return ln, nums.get("passed", 0), nums.get("failed", 0)
        m = _CARGO_LINE.search(ln)
        if m:
            return ln, int(m.group(2)), int(m.group(3))
    for ln in reversed(lines[-80:]):
        if _UNITTEST_RAN.match(ln):
            total = int(_UNITTEST_RAN.match(ln).group(1))  # type: ignore[union-attr]
            tail = " ".join(lines[-3:])
            fm = re.search(r"FAILED \((?:failures=(\d+))?(?:, )?(?:errors=(\d+))?", tail)
            failed = (int(fm.group(1) or 0) + int(fm.group(2) or 0)) if fm else 0
            return f"{ln} {'FAILED' if fm else 'OK'}", total - failed, failed
    for ln in reversed(lines[-40:]):
        if _GO_LINE.match(ln):
            return ln, None, None
    return "", None, None


def output_tail(text: str, n: int = 40) -> str:
    return "\n".join(text.splitlines()[-n:])
