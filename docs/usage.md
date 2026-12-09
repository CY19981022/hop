# Hop usage guide

[English](usage.md) · [简体中文](usage.zh-CN.md) · back to the [README](../README.md)

This guide is written against the code in this repository (v0.1, pre-alpha). Anything not implemented yet is
marked **planned**; the behaviour of planned features may still change.

## Contents

- [Install](#install) · [Concepts](#concepts) · [Commands](#commands) · [Typical flows](#typical-flows)
- [Environment variables](#environment-variables) · [Configuration file](#configuration-file)
- [Exit codes](#exit-codes) · [Pack format](#pack-format) · [Troubleshooting](#troubleshooting)

## Install

Requirements: Python ≥ 3.10, `git`. No runtime dependencies. Hop is **not on PyPI yet** (TODO: update when
published), so install from a clone:

```bash
git clone https://github.com/CY19981022/hop && cd hop       # TODO: confirm the public repo URL

# pipx (isolated environment, `hop` on PATH)
pipx install .                    # later, after `git pull`: pipx install --force .

# uv tool (same idea)
uv tool install .                 # later, after `git pull`: uv tool install --force .

# development install (tests, ruff, jsonschema) - see CONTRIBUTING.md
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
```

Verify: `hop --version`, then `hop doctor`.

## Concepts

- **Source agent** (`--from`): the agent whose session you read (Claude Code, Codex CLI, Gemini CLI, OpenCode).
- **Target agent** (`--to`): the agent you hand over to.
- **Pack**: `<repo>/.hop/pack-<UTC timestamp to the microsecond>.md` (for the next agent) and `.json` (for tools, schema in
  [`schemas/handoff-pack.schema.json`](../schemas/handoff-pack.schema.json)). `.hop/` contains a `.gitignore`
  with `*`, so packs are never committed by accident.
- **Repo-only pack** (`--no-session`): built from git alone. **Works today.**
- **Session pack** (`--from <agent>`): additionally reads the agent's own session log (goal, next steps,
  decisions, failed attempts, tests, files, limit event). Works for all four agents.
- Hop never writes into an agent's session store and never forges a resumable session; the target agent gets a
  **new** session whose first prompt tells it to read the pack.

Agent names accepted by every `--from` / `--to` / `--agent` flag: `claude`, `codex`, `gemini`, `opencode`.

## Commands

Global: `hop --version`, `hop --help`, `hop <command> --help`. Running `hop` without a command prints help.

### `hop pack`

Build a handoff pack.

```
hop pack [--cwd DIR] [--from AGENT [--session ID] [--force] | --no-session] [--to AGENT]
         [--out DIR] [--format md|json|both] [--stdout] [--no-redact]
         [--rerun-tests [CMD]] [--rerun-timeout SEC] [--max-tokens N]
```

| flag | meaning |
|---|---|
| `--cwd DIR` | repo/worktree to pack (default: current directory) |
| `--from AGENT` | read the newest session for `--cwd` from this agent |
| `--session ID` | a specific session id instead of the newest (with `--from`; adapters also accept a unique prefix) |
| `--force` | use a session even when it belongs to a different project than `--cwd`. Without it, `hop pack` and `hop resume` refuse such a session with exit 1, before writing a pack (the project is the git top level of the directory). With `--force`, `hop pack` and `hop resume` use the session anyway and print a warning on stderr. `hop resume --pack` applies the same check to the `cwd` stored in the pack and does not launch the target agent when it fails; `hop watch` has its own `--force`. Whenever `--force` lets a mismatched session or pack through, Hop prints a warning |
| `--no-session` | repo state only: `git status`, `git diff` vs HEAD, recent commits; reads no agent files |
| `--to AGENT` | intended target; recorded in the pack header |
| `--out DIR` | output directory (default `<cwd>/.hop`) |
| `--format` | `md`, `json` or `both` (default). Affects **only `--stdout`**: `json` prints JSON, `md` / `both` print Markdown. When writing files Hop **always writes both** `.md` (for the agent) and `.json` (for `resume`, MCP and other tools). Afterwards Hop prints both `wrote ...` paths. |
| `--stdout` | print to stdout instead of writing files |
| `--no-redact` | **disable** secret redaction (unsafe; use only for local debugging; Hop prints a warning to stderr) |
| `--rerun-tests [CMD]` | re-run the test suite **now** and record the fresh result in the pack. Without `CMD` the test command is auto-detected; `CMD` overrides it, e.g. `--rerun-tests 'pytest -q tests/unit'`. **This executes project code.** |
| `--rerun-timeout SEC` | timeout for `--rerun-tests` (default 300) |
| `--max-tokens N` | approximate size budget of the Markdown pack, in tokens; `0` = unlimited (default 12000). The pack content is trimmed to fit, which affects both the `.md` and the `.json` |

You must give either `--from` or `--no-session`; otherwise Hop exits with 1.

```bash
hop pack --no-session --to codex          # writes .hop/pack-<ts>.md and .json, prints their paths
hop pack --no-session --stdout            # print Markdown, write nothing
hop pack --no-session --stdout --format json | jq .git.branch
hop pack --from claude --to codex         # newest Claude Code session of this directory + repo state
hop pack --from codex --session <id>      # a specific session
```

Both files are always written, and both paths are printed (`wrote .../pack-<ts>.md` and
`wrote .../pack-<ts>.json`). Afterwards Hop always prints a redaction line such as
`redacted 1 secret(s) {'aws-access-key': 1} (best-effort regex+entropy; review before sharing)`.
Untracked files are listed in the pack but their content is **not** included.

### `hop resume`

Pack, then start the target agent in the same worktree.

```
hop resume --to AGENT|auto [--cwd DIR] [--from AGENT [--session ID] [--force] | --no-session] [--prefer LIST]
           [--mode interactive|exec] [--pack FILE] [--dry-run]
           [--rerun-tests [CMD]] [--rerun-timeout SEC] [--max-tokens N] [-- AGENT_ARGS...]
```

It takes the same source flags as `pack` (`--cwd`, `--from`, `--session`, `--force`, `--no-session`), builds a redacted pack
into `<cwd>/.hop/` (or reuses `--pack`), prints `pack: <path>`, `target: <agent>` and `launch: <command>`, then
runs the command with `cwd` as working directory. `--out`, `--format`, `--stdout` and `--no-redact` are **not**
available here.

`hop resume` prints only the `.md` path (`pack: .../pack-<ts>.md`, the file for people and the target agent);
the `.json` twin is still written next to it in `.hop/`.

| flag | meaning |
|---|---|
| `--to AGENT` | **required**; the agent to hand off to: `claude`, `codex`, `gemini`, `opencode`, or `auto` |
| `--to auto` | pick the first agent in the preference order that is not the source agent, is installed (on `PATH`) and is not marked limited in `<cwd>/.hop/limits.json`. If none qualifies, Hop exits 1 |
| `--prefer LIST` | comma-separated preference order for `auto` (default: `$HOP_PREFER`, else `claude,codex,gemini,opencode`). Unknown names are ignored |
| `--mode interactive\|exec` | `interactive` (default) starts the agent's TUI; `exec` runs it non-interactively as a one-shot |
| `--pack FILE` | reuse an existing pack (`.md` or `.json` written by `hop pack`) instead of building one. `--rerun-tests` is ignored with `--pack`. If the pack's `cwd` belongs to a different project than `--cwd`, `hop resume` exits 1 without launching the target agent, unless `--force` is given (then it warns and continues) |
| `--dry-run` | write the pack and print the command; do not launch |
| `--rerun-tests [CMD]` | re-run the test suite **now** and record the fresh result in the pack (**executes project code**); `CMD` overrides the auto-detected command |
| `--rerun-timeout SEC` | timeout for `--rerun-tests` (default 300) |
| `--max-tokens N` | approximate size budget of the pack in tokens; `0` = unlimited (default 12000) |
| `-- AGENT_ARGS...` | extra arguments for the target CLI, placed before the bootstrap prompt, e.g. `hop resume --to codex -- --model X` |

An explicitly named `--to AGENT` is always honoured, even if it is the source agent or marked limited; Hop only
prints a warning on stderr. Launch commands (`interactive` / `exec`):

| `--to` | interactive (default) | `--mode exec` |
|---|---|---|
| `claude` | `claude "<bootstrap prompt>"` | `claude -p "<bootstrap prompt>"` |
| `codex` | `codex "<bootstrap prompt>"` | `codex exec "<bootstrap prompt>"` |
| `gemini` | `gemini -i "<bootstrap prompt>"` | `gemini -p "<bootstrap prompt>"` |
| `opencode` | `opencode --prompt "<bootstrap prompt>"` | `opencode run "<bootstrap prompt>"` |

The bootstrap prompt is short and only points at the pack file (the pack itself is not stuffed into argv):
it tells the agent to read the pack, verify it with `git status` / `git diff`, and continue with the next steps.
If the target CLI is not on `PATH`, Hop prints an error (see `hop doctor`) and exits 1. The exit code of the
target CLI is passed through. Hop never adds login flags and never touches credentials: it starts the CLI as you
would, so only agents you are already logged in to can do work.

```bash
hop resume --no-session --to gemini --dry-run     # preview
hop resume --no-session --to codex                # really start codex here
hop resume --from claude --to codex               # read the newest Claude Code session, pack, start codex
hop resume --from codex --session <id> --to gemini
hop resume --from claude --to auto --dry-run      # let Hop choose the next installed, non-limited agent
hop resume --pack .hop/pack-20261208T160000Z.json --to gemini
hop resume --from claude --to codex --mode exec   # non-interactive one-shot
```

### `hop watch`

Detect that an agent hit its usage limit and hand off to another agent - automatically, or after asking you.

```
hop watch [--agent AGENT] [--to AGENT|auto] [--prefer LIST] [--mode interactive|exec]
          [--target-arg ARG] [--on-limit prompt|switch|pack] [--once] [--log FILE] [--force]
          [--interval SEC] [--max-hops N] [--cooldown SEC] [--kill-grace SEC] [--cwd DIR]
          [--rerun-tests [CMD]] [--rerun-timeout SEC] [--max-tokens N] [-- CMD...]
```

#### Two modes

| mode | how to start it | how it detects the limit |
|---|---|---|
| **log** | `hop watch --agent claude` (optionally `--log FILE`) | Polls the agent's newest session for `--cwd` through its adapter (structured limit events, text patterns as fallback). With `--log FILE` it tails that raw session file instead (structured JSON-line detection, regex fallback), which also works without an adapter. In continuous mode, records that were already in the file when watching started count as history and are ignored. |
| **wrapper** | `hop watch -- claude ...` (everything after `--` is the agent command) | Runs the agent as a child process and mirrors its output to your terminal, scanning it for limit wording. The agent is inferred from the command name (`.exe`/`.cmd` suffixes and paths are stripped) unless `--agent` is given. |

Wrapper mode uses a **pseudo-terminal (pty)** on POSIX when both stdin and stdout are terminals, so TUIs keep
working and keystrokes are forwarded. Otherwise (not a terminal, or **Windows**) it uses plain pipes: output is
still mirrored and scanned, but the child does not get a terminal, so interactive TUIs may not behave normally
and your keystrokes are not forwarded to it.

#### What happens on a limit (`--on-limit`)

Hop records the limited agent in `<cwd>/.hop/limits.json` (with its reset time, or `--cooldown` from now), builds
a pack (from the adapter's session when available, otherwise reconstructed from the captured output - the pack
says so in its warnings), chooses the target, and prints `hop: pack: ...` and `hop: next: <command>` on stderr.

| `--on-limit` | behaviour |
|---|---|
| `prompt` (default) | ask `Switch to <target> now? [Y/n]` if stdin is a terminal; if it is not, do not switch - the pack and the next command are printed for you to run |
| `switch` | launch the target automatically |
| `pack` | only write the pack and print the next command; never launch |

In **wrapper** mode the target is itself run wrapped, so a chain such as claude → codex → gemini continues until
`--max-hops`. In **log** mode the target is launched and `hop watch` then exits with its exit code.

#### Options

| flag | meaning |
|---|---|
| `--agent AGENT` | agent being watched (log mode: required unless you use `-- CMD`) |
| `--to AGENT\|auto` | fallback agent; default `auto` = next installed, non-limited agent in `--prefer` order that is not the watched agent |
| `--prefer LIST` | comma-separated preference order for `auto` (default: `$HOP_PREFER`, else `claude,codex,gemini,opencode`) |
| `--mode interactive\|exec` | how to launch the fallback (same as `hop resume`) |
| `--target-arg ARG` | extra argument for the fallback CLI (repeatable), e.g. `--target-arg=--model ...` |
| `--interval SEC` | poll period in log mode (default 5) |
| `--max-hops N` | maximum automatic relays per watch run (default 3). When reached, Hop prints the next command but does not switch |
| `--cooldown SEC` | how long an agent stays "limited" when its reset time is unknown (default 3600) |
| `--kill-grace SEC` | wrapper mode: seconds between SIGTERM and SIGKILL when stopping the limited child (default 3) |
| `--once` | check once and exit - see the exit codes below |
| `--cwd DIR` | repo/worktree (default: current directory) |
| `--force` | allow a session or an agent workdir override from a different project than `--cwd` (see *Project check* below) |
| `--rerun-tests`, `--rerun-timeout`, `--max-tokens` | same as `hop pack` / `hop resume` |

#### Project check

Before packing a detected limit, `hop watch` compares the session's project with `--cwd` using the
Git worktree root. In log mode, `--log FILE` uses the session for that exact file when the adapter can
identify it. Otherwise the pack uses the watched output and any directory recorded in the log.
Wrapper mode checks the session returned by the adapter. It can reconstruct the pack from the
wrapped output when the session is unavailable, and retains the previous pack reference if Hop started
the wrapped agent.

Before that project check, wrapper mode discards a stored session that is stale (its last record
is older than the start of the wrapped child) or unrelated (Hop started the wrapped agent with a
launch prompt that the stored session does not contain). Such a session is replaced by a pack
reconstructed from the wrapped output, even if it belongs to another project. The start time keeps
sub-second precision and is compared with the session time in UTC; a session timestamp without
fractional seconds counts as stale only when its whole second ends before the child started.

Hop also checks known working-directory options before launching a child, including Codex `-C` /
`--cd` and OpenCode `--dir`. The check needs a directory from the option, the adapter, or the log.
A project mismatch exits with code 1 and prevents the fallback launch. With `--force`, Hop warns
and continues. In `--on-limit pack` mode, Hop checks the source and writes its pack without launching
the fallback.

#### Loop protection

Every detected limit is stored in `<cwd>/.hop/limits.json` with an "unavailable until" time: the reset time the
agent reported, or now + `--cooldown` if unknown. A limited agent is never picked as an `auto` target before
that time (an explicit `--to AGENT` is still honoured, with a warning), and each run relays at most `--max-hops`
times.

#### Exit codes

| situation | exit code |
|---|---|
| log mode, `--once`, no limit detected (prints `hop: no usage limit detected`) | 0 |
| log mode, `--once`, limit detected but nothing launched (`--on-limit pack`, declined prompt, `--max-hops` reached, no fallback available) | 1 |
| log mode, `--once`, limit detected and the target was launched | the target's exit code |
| wrapper mode: the wrapped agent exits without a limit | the agent's exit code |
| wrapper mode: limit detected and no relay happened | 0, or **1 if `--once`** was given |
| wrapper mode: relayed; the last wrapped agent exits | that agent's exit code |
| bad input (neither `--agent` nor a command; `--max-hops`/`--cooldown` negative; `--once` with a missing `--log` file) | 1 |
| log mode and the adapter is not implemented | 2 (all four adapters are implemented now) |
| Ctrl-C | 130 |

`hop watch --help` says the same for `--once`: "log mode: check once and exit (0 = no limit; 1 = limit found but
no relay; target launched = target's exit code). wrapper mode: never exits early, only makes 'limit found but no
relay' exit 1 instead of 0".

#### Limitations

* Windows: no pty (see *Two modes*); Hop stops the child with `terminate()` instead of a process-group signal.
* Detection is best-effort text/structured matching of known limit messages; a new wording may be missed.
* A pack reconstructed from terminal output is thinner than one built from the agent's session log.
* Hop only starts CLIs you are already logged in to; it never reads or writes credentials.
* **Unattended chained handoffs are experimental.** With `--on-limit switch` (especially in wrapper mode,
  where the target is wrapped again), Hop switches agents without asking you. Review the pack it writes
  before you rely on the next agent; the default `--on-limit prompt` asks first when stdin is a terminal.

```bash
hop watch -- claude                                   # wrapper: run claude under watch, ask on a limit
hop watch --on-limit switch --to codex -- claude      # wrapper: switch to codex automatically
hop watch --agent claude --once                       # log mode: check the newest Claude session once
hop watch --agent codex --log ~/.codex/sessions/.../rollout-....jsonl --on-limit pack
```

### `hop list`

```
hop list [--agent AGENT] [--cwd DIR | --all] [--limit N]
```

Lists sessions per agent, newest first.

| flag | meaning |
|---|---|
| `--agent AGENT` | only this agent |
| `--cwd DIR` | only sessions started in this directory (**default: the current directory**) |
| `--all` | list sessions from **every** directory; mutually exclusive with `--cwd` (combining them is an argparse error, exit 2) |
| `--limit N` | max rows per agent (default 10) |

Each row is `session id`, `updated at`, `directory`, `title`. An agent with no matching sessions prints
`(no sessions)`.

### `hop doctor`

```
hop doctor
```

Prints the Hop and Python versions, whether `git` is found, and for each agent: CLI path (or "not on PATH"),
whether its session store exists (`found` / `missing`) and whether its adapter is `ready` or a `stub`.

### `hop mcp`

MCP server over stdio, so an agent (Claude Code, Codex, Gemini CLI, OpenCode) can build and read packs itself.

```
hop mcp [serve|tools|config|install-integrations] ...
```

| subcommand | what it does |
|---|---|
| `serve` | serve MCP on stdin/stdout - this is what agents spawn. **Default when no subcommand is given** (`hop mcp` = `hop mcp serve`) |
| `tools` | list the MCP tools: `hop_pack`, `hop_list_sessions`, `hop_read_pack`, `hop_status` (name + description) |
| `config [--agent AGENT]` | print how to register the server with an agent, e.g. `claude mcp add --scope user hop -- hop mcp`, `codex mcp add hop -- hop mcp`, plus the generic stdio entry `{"command": "hop", "args": ["mcp"]}` |
| `install-integrations` | same as `hop install-integrations` (below) |

Hop never edits an agent's settings file itself; `config` only prints the command/snippet to use.
Protocol versions spoken: 2025-06-18, 2025-03-26, 2024-11-05.

`hop_pack` checks that the selected session belongs to `cwd`. Pass `force: true` in the MCP arguments
to combine projects intentionally. The response then includes a warning.

#### The `hop_status` tool

`hop_status` answers "has this agent hit its usage/rate limit, or is it close?". It reads the newest session of
`agent` for `cwd` (or the session given by `session_id`) and returns a text summary plus structured data.

| argument | meaning |
|---|---|
| `agent` | **required**; the agent to check (normally the calling agent) |
| `cwd` | repo / worktree directory (default: the server's working directory) |
| `session_id` | a specific session (default: newest) |
| `recent_text` | recent terminal / error output to scan for limit wording |
| `warn_percent` | usage percentage at which to report `near_limit` (default 80, range 0-100). Set it **per call** by passing this argument in the MCP tool call; there is no config file or environment variable for it |

`state` in the result, in priority order:

| `state` | meaning |
|---|---|
| `limit_reached` | a usage-limit hit is still in force |
| `near_limit` | no active hit, and the newest recorded usage reading (0-100) is in `[warn_percent, 100)` |
| `ok` | no active limit signal (a past limit may have been recorded and recovered from) |
| `unknown` | Hop could not read a session (e.g. none found) and no `recent_text` matched |

Recovery and readings:

* A recorded limit counts as **recovered** once the agent produced a normal assistant message after it, or a
  usage reading **below 100 %** was taken **later** than it.
* A usage reading that is **older than the newest** recorded limit event is ignored (it cannot clear the limit
  and does not trigger `near_limit`).
* A limit found in `recent_text` has no timestamp, so it cannot be shown to be recovered: it always gives
  `limit_reached`.
* Without a usage reading in the log, `near_limit` can never be reported; a note says so.

Structured fields of the result: `agent`, `state`, `limit_event` (message, window, reset time, timestamp of
the active hit, or `null`), `used_percent` (newest usage reading, 0-100), `usage_window` (which limit window the
reading refers to), `usage_at` (when the reading was taken), `warn_percent`, `notes`, and `session_id` when a
session was read.

### `hop install-integrations`

Installs Hop's skill / slash-command files into an agent's **user** config directory.

```
hop install-integrations --agent {claude|codex|gemini|opencode|all} [--apply] [--dry-run] [--home HOME]
```

| flag | meaning |
|---|---|
| `--agent` | **required**; `all` = the four supported agents |
| `--apply` | really write the files |
| `--dry-run` | show the plan only - **this is the default**; the flag is kept for explicitness |
| `--home HOME` | treat this directory as `$HOME` (also ignores `CLAUDE_CONFIG_DIR` / `CODEX_HOME` / `XDG_*`); handy for testing |

What gets written (per agent):

| agent | files |
|---|---|
| claude | `~/.claude/skills/hop/SKILL.md`, `~/.claude/commands/handoff.md` |
| codex | `~/.codex/skills/hop/SKILL.md`, `~/.codex/prompts/handoff.md`, a marked block in `~/.codex/AGENTS.md` |
| gemini | `~/.gemini/extensions/hop/{gemini-extension.json, GEMINI.md, commands/handoff.toml}` |
| opencode | `~/.config/opencode/skill/hop/SKILL.md`, `~/.config/opencode/command/handoff.md`, a marked block in `~/.config/opencode/AGENTS.md` |

Rules: existing files that differ are **backed up first** (`<name>.hop-bak-<timestamp>`); files shared with you
(`AGENTS.md`, `GEMINI.md`) are never replaced - Hop maintains one marked block
(`<!-- hop:begin -->` … `<!-- hop:end -->`) inside them; symlinked destinations are refused; agent settings
files (`settings.json`, `config.toml`, `opencode.json`) are never edited. Each agent's output also ends with an
`MCP:` line telling you how to register the MCP server. Exit codes: 0 ok, 1 error (`--apply` with `--dry-run`,
symlink, damaged marker block, unwritable destination).

## Typical flows

### A. Cold start: continue in another agent with the repo state only

Claude Code hit its limit in the middle of a fix, work is uncommitted:

```bash
cd ~/work/acme-todo
hop doctor                                      # is codex on PATH?
hop pack --no-session --to codex                # inspect .hop/pack-*.md if you like
hop resume --no-session --to codex              # codex starts, reads the pack, continues
```

Codex does not know *what you were trying*; it sees the verified repo state and the diff. Add one sentence of
intent in the prompt box of the new agent if needed.

### B. Full session handoff

```bash
hop list --agent claude                         # which Claude Code sessions exist for this directory?
hop pack --from claude --to codex               # write .hop/pack-*.md + .json and read it first if you like
hop resume --from claude --to codex             # reads the newest Claude session for this directory, packs, starts codex
hop resume --from claude --session <id> --to gemini
```

The pack then also carries *Next steps* (first section), goal, decisions, failed attempts, the last test run,
files touched and the usage-limit event.

### C. Automatic relay

```bash
hop watch --on-limit switch -- claude           # wrapper: run claude; on a limit, switch to the next agent
hop watch --agent claude --to codex             # log mode: poll the newest Claude session, hand off to codex
```

See [`hop watch`](#hop-watch) for the two modes, `--on-limit`, and the exit codes.

### D. Feed a pack to a tool

```bash
hop pack --no-session --stdout --format json > pack.json     # schema: schemas/handoff-pack.schema.json
```

Or let the agent do it: register `hop mcp` (see `hop mcp config`) and the agent can call `hop_pack` /
`hop_read_pack` itself.

### E. Inspect before you trust

Packs may miss a secret. Open `.hop/pack-*.md`, look for `[REDACTED:...]` markers and at the diff, then delete
the `.hop/pack-*` files you no longer need.

## Environment variables

Hop reads these to *locate agents' session stores* (read-only) and to choose a fallback agent. None are required.

| variable | used for |
|---|---|
| `HOME` | base for `~/.claude`, `~/.codex`, `~/.gemini`, `~/.local/share/opencode` |
| `CLAUDE_CONFIG_DIR` | moves Claude Code's root (sessions under `projects/`) |
| `CODEX_HOME` | moves Codex CLI's root (sessions under `sessions/`) |
| `XDG_DATA_HOME` | moves OpenCode's data dir (`$XDG_DATA_HOME/opencode`) |
| `OPENCODE_DB` | OpenCode: use this SQLite file instead of `opencode.db` |
| `GEMINI_CLI_HOME` | Gemini CLI: replaces the home dir (sessions under `<it>/.gemini/tmp`) |
| `PATH` | finding the agent CLIs (`claude`, `codex`, `gemini`, `opencode`) and `git` |
| `HOP_PREFER` | default preference order for `--to auto` in `hop resume` / `hop watch`, comma-separated (default `claude,codex,gemini,opencode`); `--prefer` overrides it |
| `HOP_E2E=1` | **developers only**: enable end-to-end tests that need real agent CLIs |
| `SOURCE_DATE_EPOCH` | pins `created_at` (and timestamps Hop records for a test run) to this time, given as integer seconds since the Unix epoch (the reproducible-builds convention); an invalid value is ignored and the real clock is used |

Session stores per agent (verified against the adapters; see [formats.md](formats.md)):

| agent | location |
|---|---|
| Claude Code | `~/.claude/projects/<slug>/<sessionId>.jsonl` (sub-agent logs live one level deeper and are not listed as sessions) |
| Codex CLI | `~/.codex/sessions/YYYY/MM/DD/rollout-<ts>-<uuid>.jsonl` (`archived_sessions/` is searched by `load`) |
| Gemini CLI | `~/.gemini/tmp/<project>/chats/session-<ts>-<id8>.json` (legacy) or `.jsonl` (modern) |
| OpenCode | `~/.local/share/opencode/opencode.db` (SQLite), else legacy `storage/{session,message,part}/**.json` |

## Configuration file

**v0.1 has no configuration file.** All behaviour comes from command-line flags and the variables above.


## Exit codes

| code | meaning |
|---|---|
| 0 | ok |
| 1 | error / bad input (e.g. neither `--from` nor `--no-session`; no session found; target CLI not on PATH) |
| 2 | not implemented yet (only if an adapter is a stub); also argparse's exit code for invalid flags (e.g. `hop list --cwd X --all`) |
| 130 | interrupted (Ctrl-C) |

(`argparse` itself exits 2 for invalid flag values.)

## Pack format

Markdown section order is part of the contract. **`Next steps` is the first section**, then:
`Next steps` → `Goal` → `Repo state (verified)` (changed files, diff stat, full diff, withheld files, recent
commits, `Stashes`) → `Last test run` → `Files touched in the session` → `User messages` → `Decisions` →
`Failed attempts (do not repeat)` → `Open questions` → `Why the handoff happened` → `Conversation tail`; the
footer reports redactions and an estimated size. Some sections appear only when they have content (e.g.
`User messages`, `Stashes`, `Open questions`, `Why the handoff happened`).

- **`User messages`** lists the user's turns of the session in order (`**Turn N**` plus the quoted text).
  Each turn is cut at 2,000 characters; all turns together are capped at 12,000 characters and at 25% of
  `--max-tokens`. If they do not fit, the earliest turn (the original task) and the newest turns are kept, and
  the omitted turns in the middle are reported. Unlike `Decisions`, this does not depend on cue words such as
  *must* or *never*.
- **`Stashes`** (inside `Repo state (verified)`, after `Recent commits`) lists `git stash` entries, newest
  first: ref, date and message, plus a diff stat for the newest 5. The stash diff itself is not included.
- **`Conversation tail`** is chosen by a character budget (6,000 characters) instead of a fixed number of
  messages. User turns get the budget first and are kept up to 1,500 characters each; assistant, tool and
  system messages are compressed to 300 characters.
- **Latest instruction.** Hop looks for the newest user turn that changes direction: a *pause* (pause,
  stop working, don't edit any files, read-only; 暂停, 先别改, 不要修改文件), a *redirect* (instead, never
  mind, change of plan; 改做, 换个思路, 算了), or a *resume* that lifts an earlier pause (go ahead, resume,
  you can edit again; 继续实现, 恢复). If the newest such turn is a resume, nothing is shown. Otherwise the
  turn is stored as `latest_instruction` and shown in bold at the top of `## Next steps`:
  `**最新指令 / Latest instruction** (user turn N) - this overrides every earlier plan, ...`. Older next
  steps that conflict with it get the prefix `[superseded by the latest instruction] ` and move to the end
  of the list: for a pause, steps that edit, implement or commit; for a redirect, every older step. The
  first user turn (the task itself) is never an instruction, except in a session started by a Hop handoff.
  Detection is heuristic: it can miss an instruction or pick a turn that is not one.
- **Multi-hop handoffs.** If the session was started by `hop resume` / `hop watch`, its first user message
  is Hop's own bootstrap prompt ("First read the Hop handoff pack at ..."). Hop recognises that prompt and
  does not use it as the goal, a decision, a user turn, a tail message or the latest instruction. The
  parent pack is the one named in the prompt. `parent_pack` in the JSON records the path when that
  pack is available.
  The goal: when the parent pack is read, the goal is always the parent's. The session title and later
  human user turns never replace it; those turns still go to `User messages`, and if one of them changes
  direction (`改做 X`, `instead do X`) it becomes the latest instruction at the top of `## Next steps`,
  without changing the goal. If the parent pack is missing or damaged, or its goal is empty, the goal
  falls back to the one extracted from this session, excluding the bootstrap prompt itself and a session
  title derived from it.
  Also inherited from the parent:
  - `decisions` and `failed_attempts`: merged with this session's, deduplicated, at most 12 each (if more,
    the oldest entries from the parent are dropped);
  - `last_test_run`: only if this session has no test result;
  - `next_steps`: only if this session has none. If this pack ends up with no latest instruction, a
    `[superseded by the latest instruction] ` prefix inherited with those steps is removed, and the
    formerly demoted steps go back to the front of the list (each group keeps its order in the parent's
    JSON); if an instruction is still in force, each such step keeps exactly one prefix, never stacked;
  - `latest_instruction`: stays active until Hop detects a new direction or an explicit resume in this
    session. An ordinary follow-up question leaves the earlier instruction active.
  A missing or damaged parent pack only adds a warning.
- **File names.** Packs are written as `pack-<UTC date>T<time>-<microseconds>Z.md` / `.json`, e.g.
  `pack-20261208T093000-123456Z.md`. The pair is created exclusively, and on a name collision a `-2`,
  `-3`, ... suffix is added, so an existing pack is never overwritten.
- `created_at` uses the UTC clock, or the time given by `SOURCE_DATE_EPOCH` (see
  [Environment variables](#environment-variables)).

Each written pack is two files: `.md` for the agent and `.json` for tools. The JSON twin has the keys `schema_version`,
`hop_version`, `created_at`, `source_agent`, `target_agent`, `session_id`, `cwd`, `parent_pack`, `facts`, `git`,
`files_touched`, `last_test_run`, `recent_messages`, `user_messages`, `latest_instruction`, `limit_event`, `redactions`, `warnings`. Consumers must
ignore unknown keys. Full contract: [ARCHITECTURE.md](ARCHITECTURE.md).

## Troubleshooting

| symptom | cause / fix |
|---|---|
| `choose --from <agent> ..., or pass --no-session` | you gave no source; add `--no-session` for repo-only |
| `no Claude Code sessions found for <dir>` | no session of that agent for this directory: try `hop list --agent claude --all`, or use `--no-session` |
| `'codex' not found on PATH` | install that CLI, then re-check with `hop doctor` |
| pack says `not a git repository` | run from inside a git repo or pass `--cwd` |
| `hop: command not found` after `pipx install` | run `pipx ensurepath` and restart the shell |
| a secret survived in a pack | redaction is best-effort; delete the pack, rotate the secret, and open an issue (see [SECURITY.md](../SECURITY.md)) |
