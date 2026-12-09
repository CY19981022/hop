"""`hop watch` - detect usage-limit exhaustion and hand off automatically. OWNER: module F.

Two modes:

* **wrapper**  ``hop watch [--to auto] -- claude ...``  runs the agent CLI as a child process,
  mirrors its output to the terminal (through a pty on POSIX when attached to a terminal, so TUIs
  keep working; plain pipes otherwise), scans the output with ``hop.limits`` and, on a limit,
  stops the child, packs, and switches to the next agent - which is wrapped the same way, so a
  chain claude -> codex -> gemini continues until ``--max-hops``.
* **log**  ``hop watch --agent claude [--log FILE]`` polls the agent's newest session for ``cwd``
  through its adapter (structured ``Session.limit_events``), or tails a raw session file with
  ``--log`` (structured JSON-line detection, regex fallback).

Loop protection: every detected limit is stored in ``<cwd>/.hop/limits.json`` with its reset time
(or ``--cooldown``); limited agents are never chosen again before that time, and each watch run
performs at most ``--max-hops`` relays.

What happens on a limit is ``--on-limit``: ``prompt`` (ask on a terminal; otherwise just print the
command), ``switch`` (launch automatically) or ``pack`` (write the pack, print the command).
Hop only starts CLIs the user is already logged in to; it never reads or writes credentials.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from hop.adapters import adapter_names, get_adapter
from hop.commands._common import (
    EXIT_ERROR,
    EXIT_NOT_IMPLEMENTED,
    EXIT_OK,
    AgentProjectMismatch,
    agent_project_directory,
    err,
    project_mismatch_error,
    same_project,
)
from hop.commands.resume import (
    add_pack_arguments,
    add_target_arguments,
    choose_target,
    pack_options,
    preference,
    prepare_handoff,
)
from hop.launch import Which, build_argv, format_command, resolve_argv
from hop.limits import (
    LimitState,
    detect_any,
    detect_limit,
    parse_iso,
    scan_log_text,
    strip_ansi,
)
from hop.model import LimitEvent, Message, Session
from hop.pack.multihop import find_bootstrap, parse_bootstrap

HELP = "watch an agent session and hand off automatically when it hits a usage limit"

TAIL_BYTES = 16_000  # rolling output window kept for detection + the pack
SCAN_OVERLAP = 600  # re-scan this much old text so a message split across reads still matches

Confirm = Callable[[str], bool]
Sleep = Callable[[float], None]


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("--cwd", type=Path, default=Path.cwd())
    p.add_argument(
        "--agent",
        choices=adapter_names(),
        help="agent being watched (wrapper mode infers it from the command name)",
    )
    p.add_argument(
        "--to",
        dest="target",
        choices=[*adapter_names(), "auto"],
        default="auto",
        help="fallback agent (default: auto = next installed, non-limited agent in --prefer order)",
    )
    add_target_arguments(p)
    p.add_argument(
        "--target-arg",
        action="append",
        default=[],
        metavar="ARG",
        help="extra argument for the fallback CLI (repeatable), e.g. --target-arg=--model ...",
    )
    add_pack_arguments(p)
    p.add_argument(
        "--force",
        action="store_true",
        help="relay even when the watched session belongs to a different project than --cwd",
    )
    p.add_argument("--log", type=Path, help="tail this raw session log file instead of the adapter")
    p.add_argument(
        "--on-limit",
        choices=["prompt", "switch", "pack"],
        default="prompt",
        help="on a limit: ask (default), switch automatically, or only write the pack",
    )
    p.add_argument(
        "--once",
        action="store_true",
        help="log mode: check once and exit (0 = no limit; 1 = limit found but no relay; "
        "target launched = target's exit code). wrapper mode: never exits early, only makes "
        "'limit found but no relay' exit 1 instead of 0",
    )
    p.add_argument("--interval", type=float, default=5.0, help="poll seconds (log mode)")
    p.add_argument("--max-hops", type=int, default=3, help="max automatic relays per run")
    p.add_argument(
        "--cooldown",
        type=float,
        default=3600.0,
        help="seconds an agent stays 'limited' when its reset time is unknown",
    )
    p.add_argument(
        "--kill-grace", type=float, default=3.0, help="seconds between SIGTERM and SIGKILL"
    )
    p.add_argument(
        "command",
        nargs=argparse.REMAINDER,
        help="wrapper mode: the agent command to run, after `--` (e.g. -- claude)",
    )


# --------------------------------------------------------------------------- child process


@dataclass
class ChildResult:
    returncode: int
    event: LimitEvent | None
    tail: str  # ANSI-stripped last output


def agent_from_command(argv: Sequence[str]) -> str | None:
    if not argv:
        return None
    name = argv[0].replace("\\", "/").rsplit("/", 1)[-1].lower()  # Windows paths too
    for suffix in (".exe", ".cmd", ".bat", ".ps1"):
        name = name.removesuffix(suffix)
    return name if name in adapter_names() else None


def run_child(
    argv: Sequence[str],
    cwd: Path,
    agent: str | None,
    *,
    out=None,
    use_pty: bool | None = None,
    kill_grace: float = 3.0,
    ignore: Sequence[str] = (),
) -> ChildResult:
    """Run ``argv``, mirror its output to ``out``, stop it as soon as a limit is detected.

    ``ignore`` = texts to blank out before detection (e.g. the bootstrap prompt echoed by a TUI).
    """
    out = out if out is not None else sys.stdout
    if use_pty is None:
        use_pty = os.name == "posix" and sys.stdin.isatty() and sys.stdout.isatty()
    chunks: queue.Queue[bytes | None] = queue.Queue()
    restore: Callable[[], None] = lambda: None  # noqa: E731

    if use_pty:
        import pty

        master, slave = pty.openpty()
        _copy_winsize(slave)
        proc = subprocess.Popen(
            list(argv), cwd=cwd, stdin=slave, stdout=slave, stderr=slave, start_new_session=True
        )
        os.close(slave)
        _start_reader(lambda: _read_fd(master), chunks)
        if sys.stdin.isatty():
            restore = _forward_stdin(master)
    else:
        proc = subprocess.Popen(
            list(argv), cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
        )
        assert proc.stdout is not None
        stream = proc.stdout
        _start_reader(lambda: stream.read1(4096), chunks)

    tail = ""
    event: LimitEvent | None = None
    try:
        while True:
            try:
                data = chunks.get(timeout=0.2)
            except queue.Empty:
                if proc.poll() is not None and chunks.empty():
                    break
                continue
            if data is None:
                break
            _write(out, data)
            old_len = len(tail)
            tail = (tail + strip_ansi(data.decode("utf-8", "replace")))[-TAIL_BYTES:]
            window = tail[max(0, min(old_len, len(tail)) - SCAN_OVERLAP) :]
            for text in ignore:
                window = window.replace(text, " ")
            event = (
                detect_limit(agent, window) if agent else detect_any(window, list(adapter_names()))
            )
            if event:
                break
    except KeyboardInterrupt:
        _stop(proc, kill_grace)
        restore()
        return ChildResult(130, None, tail)
    if event:
        _stop(proc, kill_grace)
    rc = proc.wait()
    restore()
    if use_pty:
        with contextlib.suppress(OSError):
            os.close(master)
    return ChildResult(rc, event, tail)


def _write(out, data: bytes) -> None:
    buf = getattr(out, "buffer", None)
    if buf is not None:
        buf.write(data)
    else:
        out.write(data.decode("utf-8", "replace"))
    with contextlib.suppress(Exception):
        out.flush()


def _start_reader(read: Callable[[], bytes], q: queue.Queue[bytes | None]) -> None:
    def loop() -> None:
        while True:
            try:
                data = read()
            except (OSError, ValueError):
                data = b""
            if not data:
                q.put(None)
                return
            q.put(data)

    threading.Thread(target=loop, daemon=True).start()


def _read_fd(fd: int) -> bytes:
    return os.read(fd, 4096)  # EIO on Linux when the child side closes -> treated as EOF


def _copy_winsize(slave: int) -> None:
    try:
        import fcntl
        import termios

        ws = fcntl.ioctl(sys.stdout.fileno(), termios.TIOCGWINSZ, b"\0" * 8)
        fcntl.ioctl(slave, termios.TIOCSWINSZ, ws)
    except (OSError, ImportError, ValueError):
        pass


def _forward_stdin(master: int) -> Callable[[], None]:
    """Put our terminal in raw mode and copy keystrokes to the child; returns a restorer."""
    import termios
    import tty

    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    tty.setraw(fd)
    stop = threading.Event()

    def loop() -> None:
        import select

        while not stop.is_set():
            r, _, _ = select.select([fd], [], [], 0.2)
            if r:
                data = os.read(fd, 1024)
                if not data:
                    return
                with contextlib.suppress(OSError):
                    os.write(master, data)

    threading.Thread(target=loop, daemon=True).start()

    def restore() -> None:
        stop.set()
        termios.tcsetattr(fd, termios.TCSADRAIN, old)

    return restore


def _stop(proc: subprocess.Popen, grace: float) -> None:
    if proc.poll() is not None:
        return
    with contextlib.suppress(OSError):
        if os.name == "posix":
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except (OSError, PermissionError):
                proc.terminate()
        else:
            proc.terminate()
    try:
        proc.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(OSError):
            proc.kill()


# --------------------------------------------------------------------------- session for the pack


def _load_session(agent: str, cwd: Path) -> Session | None:
    """Newest session of ``agent`` for ``cwd`` via its adapter; None if unavailable."""
    try:
        ad = get_adapter(agent)
        if not ad.implemented:
            return None
        refs = ad.list_sessions(cwd)
        return ad.load(refs[0].session_id) if refs else None
    except Exception:  # adapter bugs must not break the handoff; we fall back to output
        return None


def _load_log_session(agent: str, log: Path, cwd: Path) -> Session | None:
    """Use the session associated with the watched file, when the adapter can identify it."""
    log = log.resolve()
    try:
        adapter = get_adapter(agent)
        for ref in adapter.list_sessions(cwd):
            if ref.path and Path(ref.path).resolve() == log:
                session = adapter.load(ref.session_id)
                if session.source_path and Path(session.source_path).resolve() == log:
                    return session
    except (OSError, LookupError, NotImplementedError):
        pass
    return None


_FRACTIONAL_SECONDS = re.compile(r"\d\d:\d\d:\d\d[.,]\d")


def _timestamp_resolution(text: str | None) -> timedelta:
    """Smallest step the stored timestamp can express: 1 us if it has fractional seconds, else 1 s."""
    if text and _FRACTIONAL_SECONDS.search(text):
        return timedelta(microseconds=1)
    return timedelta(seconds=1)


def session_belongs_to_child(session: Session, started: datetime, bootstrap: str | None) -> bool:
    """False when a stored session is stale (older than the wrapped child) or unrelated to it.

    ``started`` keeps sub-second precision and both timestamps are compared in UTC. A stored
    timestamp without fractional seconds only says "somewhere in that second", so it counts as
    older only when its whole second ends before ``started``. A session without a usable
    timestamp is not treated as stale.
    """
    updated = parse_iso(session.updated_at)
    if updated is not None:
        updated = updated.astimezone(timezone.utc)
        started = started.astimezone(timezone.utc)
        if updated + _timestamp_resolution(session.updated_at) <= started:
            return False
    # an unrelated session can be newer than our child
    return not (bootstrap and find_bootstrap(session.messages) != parse_bootstrap(bootstrap))


def session_for_pack(
    agent: str | None,
    cwd: Path,
    ev: LimitEvent,
    tail: str,
    loader: Callable[[str, Path], Session | None] = _load_session,
    *,
    bootstrap: str | None = None,
) -> Session:
    """The adapter's session when possible, else one reconstructed from the captured output."""
    sess = loader(agent, cwd) if agent else None
    if sess is not None:
        if not sess.limit_events:
            sess.limit_events.append(ev)
        return sess
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    lines = [ln for ln in tail.splitlines() if ln.strip()][-40:]
    return Session(
        agent=ev.agent or agent or "unknown",
        session_id=f"hop-watch-{now}",
        cwd=str(cwd),
        updated_at=now,
        messages=[
            *([Message(role="user", text=bootstrap)] if bootstrap else []),
            Message(role="tool", text="\n".join(lines), kind="message", timestamp=now),
            Message(role="assistant", text=ev.message, kind="limit", timestamp=now),
        ],
        limit_events=[ev],
        warnings=[
            "session reconstructed by `hop watch` from terminal output (no adapter session); "
            "facts may be thin - rely on the repo state section"
        ],
    )


# --------------------------------------------------------------------------- handoff


@dataclass
class Ctx:
    args: argparse.Namespace
    cwd: Path
    state: LimitState
    which: Which
    runner: Callable[[Sequence[str], Path], int] | None
    confirm: Confirm
    child: Callable[..., ChildResult]
    loader: Callable[[str, Path], Session | None]
    hops: int = 0


@dataclass
class Relay:
    argv: list[str]
    session_cwd: Path


def _default_confirm(question: str) -> bool:
    if not sys.stdin.isatty():
        return False
    try:
        return input(f"{question} [Y/n] ").strip().lower() in ("", "y", "yes")
    except EOFError:
        return False


def _handle_limit(ctx: Ctx, source: str | None, ev: LimitEvent, session: Session) -> Relay | None:
    """Record the limit, build the pack and prepare the next launch if requested."""
    a = ctx.args
    until = ctx.state.mark_limited(ev, cooldown=timedelta(seconds=a.cooldown))
    ctx.state.save()
    print(
        f"\nhop: {ev.agent} hit a usage limit (until {until.isoformat()}): {ev.message[:160]}",
        file=sys.stderr,
    )
    choice = choose_target(
        a.target, source=source, state=ctx.state, prefer=preference(a.prefer), which=ctx.which
    )
    for r in choice.reasons:
        print(f"hop: {r}", file=sys.stderr)
    target = choice.target
    extra = list(a.target_arg)
    if extra[:1] == ["--"]:
        extra = extra[1:]  # `--target-arg -- --model x` style: drop the separator
    target_cwd = ctx.cwd
    if a.on_limit != "pack":
        target_cwd = agent_project_directory(target, extra, ctx.cwd, force=a.force)
    md, _pack = prepare_handoff(ctx.cwd, session, target, pack_opts=pack_options(a))
    print(f"hop: pack: {md}", file=sys.stderr)
    if target is None:
        err(
            "no fallback agent available (all limited / missing); resume later with "
            "`hop resume --pack ... --to <agent>`"
        )
        return None
    argv = build_argv(target, md, ctx.cwd, mode=a.mode, extra_args=extra)
    print(f"hop: next: {format_command(argv)}", file=sys.stderr)
    if ctx.hops >= a.max_hops:
        err(f"--max-hops {a.max_hops} reached; not switching automatically")
        return None
    if a.on_limit == "pack":
        return None
    if a.on_limit == "prompt" and not ctx.confirm(f"Switch to {target} now?"):
        return None
    resolved = resolve_argv(argv, ctx.which)
    if resolved is None:
        err(f"{argv[0]!r} not found on PATH")
        return None
    ctx.state.record_relay(source, target)
    ctx.state.save()
    ctx.hops += 1
    return Relay(resolved, target_cwd)


def _wrapper(ctx: Ctx, command: list[str]) -> int:
    agent = ctx.args.agent or agent_from_command(command)
    argv: list[str] | None = resolve_argv(command, ctx.which)
    if argv is None:
        err(f"{command[0]!r} not found on PATH")
        return EXIT_ERROR
    source_cwd = agent_project_directory(agent, argv[1:], ctx.cwd, force=ctx.args.force)
    bootstrap = None
    while True:
        started = datetime.now(timezone.utc)  # full precision: sessions carry milliseconds
        # The target may echo Hop's prompt, including words used by limit detection.
        ignore = [bootstrap] if bootstrap else []
        res = ctx.child(argv, ctx.cwd, agent, kill_grace=ctx.args.kill_grace, ignore=ignore)
        if res.event is None:
            return res.returncode
        loaded = ctx.loader(agent, source_cwd) if agent else None
        # Drop a stale or unrelated stored session *before* the project check: an old session of
        # another project must not abort the relay, it is simply not used.
        if loaded is not None and not session_belongs_to_child(loaded, started, bootstrap):
            loaded = None
        if loaded is not None and not check_session_project(ctx, loaded):
            return EXIT_ERROR
        sess = session_for_pack(
            agent,
            source_cwd,
            res.event,
            res.tail,
            lambda _agent, _cwd, session=loaded: session,
            bootstrap=bootstrap,
        )
        nxt = _handle_limit(ctx, agent or res.event.agent, res.event, sess)
        if nxt is None:
            return EXIT_ERROR if ctx.args.once else EXIT_OK
        argv = nxt.argv
        agent = agent_from_command(argv)
        source_cwd = nxt.session_cwd
        bootstrap = argv[-1]


def cwd_from_log_text(agent: str, text: str) -> str | None:
    """Project directory recorded in a raw session log, if the format stores one.

    claude: top-level ``cwd``; codex: ``session_meta.payload.cwd``; opencode: ``directory``.
    Gemini chat logs carry no cwd (it is in the sibling ``.project_root`` file, see
    :func:`log_project_cwd`). Returns the first value found; None when unknown.
    """
    for line in text.splitlines():
        s = line.strip()
        if not s.startswith("{"):
            continue
        try:
            obj = json.loads(s)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        cand = obj.get("cwd")
        if not cand and isinstance(obj.get("payload"), dict):
            cand = obj["payload"].get("cwd")
        if not cand and agent == "opencode":
            cand = obj.get("directory")
        if isinstance(cand, str) and cand:
            return cand
    return None


def log_project_cwd(agent: str, log: Path, text: str) -> str | None:
    cwd = cwd_from_log_text(agent, text)
    if cwd is None and agent == "gemini":
        root_file = Path(log).parent.parent / ".project_root"  # chats/<file> -> project dir
        try:
            cwd = root_file.read_text(encoding="utf-8").strip() or None
        except OSError:
            cwd = None
    return cwd


def check_session_project(ctx: Ctx, session: Session) -> bool:
    """False when ``session`` belongs to another project and ``--force`` was not given."""
    scwd = session.cwd
    if not scwd or same_project(scwd, ctx.cwd):
        return True
    if getattr(ctx.args, "force", False):
        print(
            f"hop: warning: {session.agent} session {session.session_id} belongs to {scwd}, but "
            f"the current project is {ctx.cwd}; relaying here because of --force",
            file=sys.stderr,
        )
        return True
    err(
        project_mismatch_error(f"{session.agent} session {session.session_id}", scwd, ctx.cwd)
        + " No pack written, no fallback agent launched."
    )
    return False


def _log_mode(ctx: Ctx, agent: str, sleep: Sleep) -> int:
    a = ctx.args
    log: Path | None = a.log
    offset = 0
    baseline: dict[str, int] = {}
    if log is not None and not a.once:
        offset = log.stat().st_size if log.exists() else 0
    while True:
        ev: LimitEvent | None = None
        session: Session | None = None
        if log is not None:
            text, offset = _read_new(log, offset)
            ev = scan_log_text(agent, text) if text else None
            if ev and a.once and not _still_limited(ev):
                ev = None
            if ev:
                log_cwd = log_project_cwd(agent, log, _read_all(log))
                source_cwd = Path(log_cwd) if log_cwd else ctx.cwd
                session = session_for_pack(
                    agent,
                    source_cwd,
                    ev,
                    text[-TAIL_BYTES:],
                    lambda name, cwd: _load_log_session(name, log, cwd),
                )
        else:
            ad = get_adapter(agent)
            try:
                refs = ad.list_sessions(ctx.cwd)
                session = ad.load(refs[0].session_id) if refs else None
            except NotImplementedError as e:
                err(
                    f"{e}. The {ad.display_name} adapter is not implemented yet: "
                    "use wrapper mode (`hop watch -- <agent> ...`) or --log FILE"
                )
                return EXIT_NOT_IMPLEMENTED
            except LookupError as e:
                err(str(e))
                return EXIT_ERROR
            if session is not None:
                ev = _session_limit(session, baseline, once=a.once)
        if ev is not None and session is not None:
            if not check_session_project(ctx, session):
                return EXIT_ERROR
            nxt = _handle_limit(ctx, agent, ev, session)
            if nxt is None:
                return EXIT_ERROR if a.once else EXIT_OK
            assert ctx.runner is not None
            return ctx.runner(nxt.argv, ctx.cwd)
        if a.once:
            print("hop: no usage limit detected")
            return EXIT_OK
        sleep(a.interval)


LOG_HEAD_BYTES = 1_000_000  # cwd lives in the first records (claude/codex) or project file


def _read_all(path: Path) -> str:
    """The head of a log file (for cwd lookup); '' when unreadable."""
    try:
        with Path(path).open("rb") as f:
            return f.read(LOG_HEAD_BYTES).decode("utf-8", "replace")
    except OSError:
        return ""


def _read_new(path: Path, offset: int) -> tuple[str, int]:
    try:
        size = path.stat().st_size
    except OSError:
        return "", offset
    if size < offset:  # truncated / rotated
        offset = 0
    if size == offset:
        return "", offset
    with path.open("rb") as f:
        f.seek(offset)
        data = f.read()
    # keep an incomplete last line for the next poll
    cut = data.rfind(b"\n") + 1 if not data.endswith(b"\n") and b"\n" in data else len(data)
    return data[:cut].decode("utf-8", "replace"), offset + cut


def _still_limited(ev: LimitEvent, now: datetime | None = None) -> bool:
    until = parse_iso(ev.resets_at)
    return until is None or until > (now or datetime.now(timezone.utc))


def _session_limit(sess: Session, baseline: dict[str, int], *, once: bool) -> LimitEvent | None:
    """New limit event in ``sess`` (continuous) or a still-active one (once)."""
    events = list(sess.limit_events)
    if not events:  # fallback: adapter left limit-looking text in error/limit messages
        for m in sess.messages:
            if m.kind in ("error", "limit"):
                ev = detect_limit(sess.agent, m.text)
                if ev:
                    ev.timestamp = m.timestamp or ev.timestamp
                    events.append(ev)
    key = sess.session_id
    if once:
        if not events:
            return None
        last = events[-1]
        recovered = any(
            m.role == "assistant"
            and m.kind == "message"
            and m.timestamp
            and last.timestamp
            and m.timestamp > last.timestamp
            for m in sess.messages
        )
        return None if recovered or not _still_limited(last) else last
    if key not in baseline:
        baseline[key] = len(events)  # events that existed before we started are history
        return None
    if len(events) > baseline[key]:
        baseline[key] = len(events)
        return events[-1]
    return None


# --------------------------------------------------------------------------- command


def run(
    args: argparse.Namespace,
    *,
    which: Which | None = None,
    runner: Callable[[Sequence[str], Path], int] | None = None,
    confirm: Confirm | None = None,
    child: Callable[..., ChildResult] | None = None,
    loader: Callable[[str, Path], Session | None] | None = None,
    sleep: Sleep = time.sleep,
) -> int:
    from hop.launch import default_runner

    cwd = Path(args.cwd).resolve()
    command = list(args.command or [])
    if command and command[0] == "--":
        command = command[1:]
    if args.max_hops < 0 or args.cooldown < 0:
        err("--max-hops and --cooldown must be >= 0")
        return EXIT_ERROR
    ctx = Ctx(
        args=args,
        cwd=cwd,
        state=LimitState.for_cwd(cwd),
        which=which or shutil.which,
        runner=runner or default_runner,
        confirm=confirm or _default_confirm,
        child=child or run_child,
        loader=loader or _load_session,
    )
    try:
        if command:
            return _wrapper(ctx, command)
        if not args.agent:
            err(
                "give --agent A (log mode) or a command after `--` (wrapper mode: hop watch -- claude)"
            )
            return EXIT_ERROR
        if args.log is not None and not args.log.exists() and args.once:
            err(f"log file {args.log} does not exist")
            return EXIT_ERROR
        return _log_mode(ctx, args.agent, sleep)
    except AgentProjectMismatch as e:
        err(str(e))
        return EXIT_ERROR
