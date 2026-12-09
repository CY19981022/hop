"""Git state collector. OWNER: module E. Ground truth from the repo, never from an LLM."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable, Iterable
from pathlib import Path

from hop.model import GitCommit, GitFileState, GitFileStatus, GitStash, GitState
from hop.pack.budget import select_diff
from hop.pack.sensitive import is_sensitive_path, strip_sensitive_diff

MAX_DIFF_BYTES = 60_000
MAX_STAT_LINES = 60
MAX_STASHES = 50  # entries read from ``git stash list`` (the renderer shows fewer)
MAX_STASH_STATS = 5  # only the newest stashes get a ``--stat`` (one git call each)
MAX_STASH_STAT_LINES = 8  # per stash: head + "... N more files ..." + summary line


# Output-format settings pinned on the command line (``-c`` beats every config file, including the
# repository's own ``.git/config``): they only fix how git *prints* things, never what it reports.
_FORMAT_OVERRIDES = (
    "core.quotepath=off",
    "diff.mnemonicPrefix=false",
    "diff.noprefix=false",
    "diff.context=3",
    "diff.algorithm=myers",
    "diff.indentHeuristic=true",
    "diff.renames=true",
    "diff.submodule=short",
    "diff.ignoreSubmodules=none",
    "diff.suppressBlankEmpty=false",
    "color.ui=never",
    "color.diff=never",
    "color.status=never",
    "status.relativePaths=false",
    "log.showSignature=false",
)


def _git_env() -> dict[str, str]:
    """Environment for git: ignore the user's *global* and *system* config, keep the repo's own.

    ``GIT_CONFIG_GLOBAL``/``GIT_CONFIG_NOSYSTEM`` only switch off ``~/.gitconfig`` (and the XDG
    variant) and ``/etc/gitconfig``. The repository's ``.git/config``, ``.gitattributes`` and
    ``info/exclude`` are untouched, so a repo-local setting keeps its meaning.
    """
    env = dict(os.environ)
    for key in [k for k in env if k.startswith("GIT_CONFIG_") and k != "GIT_CONFIG_GLOBAL"]:
        del env[key]  # GIT_CONFIG_COUNT / KEY_n / VALUE_n / PARAMETERS inject config via env
    env.update(
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_OPTIONAL_LOCKS="0",
        LC_ALL="C",
    )
    return env


def _git(cwd: Path, *args: str, timeout: float = 20) -> tuple[int, str]:
    overrides = [x for kv in _FORMAT_OVERRIDES for x in ("-c", kv)]
    try:
        p = subprocess.run(
            ["git", *overrides, *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=_git_env(),
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, str(e)
    return p.returncode, p.stdout if p.returncode == 0 else (p.stderr or p.stdout)


_STATE = {
    "M": "modified",
    "A": "added",
    "D": "deleted",
    "R": "renamed",
    "C": "copied",
    "U": "conflicted",
}


def parse_porcelain_v1(out: str) -> list[GitFileStatus]:
    """Parse ``git status --porcelain=v1 -z`` output."""
    entries = out.split("\0")
    res: list[GitFileStatus] = []
    i = 0
    while i < len(entries):
        e = entries[i]
        i += 1
        if len(e) < 4:
            continue
        x, y, path = e[0], e[1], e[3:]
        orig = None
        if x in "RC":  # next NUL-separated field is the original path
            orig = entries[i] if i < len(entries) else None
            i += 1
        if x == "?" and y == "?":
            res.append(GitFileStatus(path=path, state="untracked"))
            continue
        if "U" in (x, y) or (x, y) in {("A", "A"), ("D", "D")}:
            res.append(GitFileStatus(path=path, state="conflicted"))
            continue
        if x not in " ?":
            st: GitFileState = _STATE.get(x, "unknown")  # type: ignore[assignment]
            res.append(GitFileStatus(path=path, state=st, staged=True, orig_path=orig))
        if y not in " ?":
            st = _STATE.get(y, "unknown")  # type: ignore[assignment]
            res.append(GitFileStatus(path=path, state=st, staged=False))
    return res


def _cap_stat(stat: str, max_lines: int = MAX_STAT_LINES) -> str:
    """Keep ``git diff --stat`` readable on huge changes: head + '... N more' + summary line."""
    lines = stat.strip().splitlines()
    if len(lines) <= max_lines:
        return stat.strip()
    head, summary = lines[: max_lines - 2], lines[-1]
    more = len(lines) - len(head) - 1
    return "\n".join([*head, f" ... {more} more files ...", summary])


def operation_in_progress(cwd: Path) -> str | None:
    """Name of an unfinished merge/rebase/cherry-pick/revert/bisect, or None."""
    markers = {
        "MERGE_HEAD": "merge",
        "rebase-merge": "rebase",
        "rebase-apply": "rebase",
        "CHERRY_PICK_HEAD": "cherry-pick",
        "REVERT_HEAD": "revert",
        "BISECT_LOG": "bisect",
    }
    for marker, name in markers.items():
        rc, out = _git(Path(cwd), "rev-parse", "--git-path", marker)
        if rc == 0:
            p = Path(out.strip())
            if not p.is_absolute():
                p = Path(cwd) / p
            if p.exists():
                return name
    return None


def _iso_date(s: str) -> str | None:
    """Normalise git's strict ISO date to ``+HH:MM`` form.

    git >= 2.56 prints ``%aI`` for UTC as ``...Z`` while older versions print ``...+00:00``;
    the pack always uses the numeric offset so its output does not depend on the git version.
    """
    s = s.strip()
    if not s:
        return None
    return s[:-1] + "+00:00" if s.endswith("Z") else s


def collect_stashes(cwd: Path) -> list[GitStash]:
    """``git stash list`` (newest first) with a short ``--stat`` for the newest few entries.

    Runs through the isolated git environment. Returns ``[]`` for no stashes, for a directory that
    is not a work tree (bare repo, not a repo) and when git fails. Messages and stats are *not*
    redacted here - :func:`hop.pack.redact.redact_pack` does that for every pack.
    """
    rc, out = _git(Path(cwd), "stash", "list", "--format=%gd%x1f%gs%x1f%aI")
    if rc != 0:
        return []
    stashes: list[GitStash] = []
    for line in out.splitlines():
        f = line.split("\x1f")
        if len(f) == 3 and f[0].startswith("stash@{"):
            stashes.append(GitStash(ref=f[0], message=f[1], date=_iso_date(f[2])))
        if len(stashes) >= MAX_STASHES:
            break
    for st in stashes[:MAX_STASH_STATS]:
        rc, stat = _git(Path(cwd), "stash", "show", "--stat=100", "--no-color", st.ref)
        if rc == 0:
            st.stat = _cap_stat(stat, MAX_STASH_STAT_LINES)
    return stashes


def collect_git_state(
    cwd: Path,
    *,
    max_diff_bytes: int = MAX_DIFF_BYTES,
    commits: int = 8,
    priority_paths: Iterable[str] = (),
    redact: Callable[[str], str] | None = None,
) -> GitState:
    """Collect branch, HEAD, status, diff (staged+unstaged vs HEAD) and recent commits.

    * The diff never contains the content of sensitive files (``.env``, keys, ... see
      :mod:`hop.pack.sensitive`) nor of untracked files (they are only listed in ``status``).
    * ``redact`` (optional) is applied to the *whole* diff before it is cut to size, so a
      secret can never be left half-visible by truncation.
    * Over-long diffs are cut per file by importance (``priority_paths`` first), see
      :func:`hop.pack.budget.select_diff`.
    """
    cwd = Path(cwd)
    rc, top = _git(cwd, "rev-parse", "--show-toplevel")
    if rc != 0:
        return GitState(is_repo=False, error=top.strip() or "not a git repository")
    st = GitState(is_repo=True, root=top.strip())

    rc, gd = _git(cwd, "rev-parse", "--git-dir", "--git-common-dir")
    parts = gd.split("\n")
    st.worktree = rc == 0 and len(parts) >= 2 and parts[0].strip() != parts[1].strip()

    rc, out = _git(cwd, "rev-parse", "--abbrev-ref", "HEAD")
    st.branch = out.strip() if rc == 0 else None
    if st.branch is None:  # repo without commits: HEAD is unborn
        rc, out = _git(cwd, "symbolic-ref", "--short", "HEAD")
        st.branch = out.strip() if rc == 0 else None
    rc, out = _git(cwd, "rev-parse", "HEAD")
    st.head = out.strip() if rc == 0 else None  # None on a repo with no commits

    rc, out = _git(cwd, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    if rc == 0:
        st.upstream = out.strip()
        rc, out = _git(cwd, "rev-list", "--left-right", "--count", "HEAD...@{u}")
        if rc == 0 and len(out.split()) == 2:
            st.ahead, st.behind = (int(n) for n in out.split())

    rc, out = _git(cwd, "status", "--porcelain=v1", "-z", "--untracked-files=normal")
    if rc == 0:
        st.status = parse_porcelain_v1(out)
        st.dirty = bool(st.status)

    withheld: list[str] = []
    base = ["HEAD"] if st.head else ["--cached"]  # unborn branch: only the index can differ
    diff_args = ["diff", *base, "--no-color", "--no-ext-diff", "--no-textconv"]
    rc, out = _git(cwd, *diff_args, "--stat=100")
    st.diff_stat = _cap_stat(out) if rc == 0 else ""
    rc, out = _git(cwd, *diff_args, "-U3")
    if rc == 0:
        diff, withheld = strip_sensitive_diff(out)
        if redact is not None:
            diff = redact(diff)
        sel = select_diff(diff, max_diff_bytes, priority_paths)
        st.diff, st.diff_truncated = sel.diff, sel.truncated
        withheld += [p for p in [*sel.omitted, *sel.cut] if p]
    # sensitive files are withheld whatever their state (untracked ones are never diffed at all)
    withheld += [x.path for x in st.status if is_sensitive_path(x.path)]
    st.withheld_paths = list(dict.fromkeys(withheld))
    st.operation = operation_in_progress(cwd)
    st.stashes = collect_stashes(cwd)
    if st.head:
        rc, out = _git(cwd, "log", f"-{commits}", "--pretty=format:%H%x1f%s%x1f%an%x1f%aI")
        if rc == 0:
            for line in out.splitlines():
                f = line.split("\x1f")
                if len(f) == 4:
                    st.recent_commits.append(
                        GitCommit(sha=f[0], subject=f[1], author=f[2], date=_iso_date(f[3]))
                    )
    return st
