# Hop architecture & contracts (v0.1, schema 0.1)

Hop hands a coding-agent session from one agent CLI to another. The design rule: **repo ground
truth first, narrative second, secrets never.**

```
 agent logs on disk                      repo on disk
 (~/.claude, ~/.codex,                   (git status/diff/log)
  ~/.gemini, ~/.local/share/opencode)
        │                                      │
   [adapters]  hop/adapters/<agent>.py    [pack/git.py]
        │  Session                             │  GitState
        ▼                                      ▼
   [pack/facts.py] goal·decisions·failed·next   │
   [pack/tests_detect.py] last test run         │
        └──────────────┬───────────────────────┘
                       ▼
                 HandoffPack  ──[pack/redact.py]──►  redacted pack
                       │
        ┌──────────────┼───────────────┬───────────────────┐
        ▼              ▼               ▼                   ▼
  render_markdown   JSON file     [launch.py]         MCP / skills
  (.hop/pack-*.md)  (+ schema)   argv for target      (agents call hop
                                  agent, run in same   themselves)
                                  worktree
                                       ▲
                          [limits.py + commands/watch.py]
                          detect usage-limit → trigger resume
```

## Package layout

| path | role | owner |
|---|---|---|
| `hop/model.py` | **all** shared dataclasses + JSON-schema generator | A |
| `hop/cli.py`, `hop/commands/_common.py`, `commands/{list,doctor}.py` | CLI dispatcher, shared helpers, list/doctor | A |
| `hop/adapters/base.py`, `adapters/__init__.py` | Adapter protocol, `BaseAdapter`, registry | A |
| `hop/adapters/claude.py` | Claude Code reader | B |
| `hop/adapters/codex.py` | Codex CLI reader | C |
| `hop/adapters/gemini.py`, `adapters/opencode.py` | Gemini CLI + OpenCode readers | D |
| `hop/pack/*`, `commands/pack.py` | git collector, facts, test detection, redactor, renderer, builder | E |
| `hop/launch.py`, `hop/limits.py`, `commands/{resume,watch}.py` | launcher argv, limit detection, resume, watch | F |
| `hop/mcp/`, `commands/mcp.py`, `skills/` | MCP server, agent skill files | G |
| `bench/`, `tests/fixtures/README.md` (cross-agent) | benchmark harness | H |
| `README.md`, `docs/*` (except ARCHITECTURE/formats) , demo | docs | I |

## Contract 1 - normalised session model (`hop/model.py`)

Adapters produce **`Session`** and nothing else crosses the adapter boundary:

```
Session(agent, session_id, cwd, started_at, updated_at, git_branch, model, agent_version, title,
        source_path, messages: [Message], files_touched: [FileTouch], test_runs: [TestRun],
        limit_events: [LimitEvent], warnings: [str], usage_percent?: float 0-100, usage_window?: str, usage_at?: RFC3339)
Message(role: user|assistant|system|tool, text, kind: message|thinking|summary|error|limit,
        timestamp, tool_calls: [ToolCall], id, model)
ToolCall(id, name, arguments: dict, result: str|None, is_error, exit_code, timestamp)
FileTouch(path, action: read|edit|create|delete|rename|unknown, count)
TestRun(command, exit_code, passed, failed, summary, output_tail, timestamp, source: session|repo)
LimitEvent(agent, message, window, resets_at, timestamp, used_percent: float|None  # 0-100, clamped)
# LimitEvent = actual limit HIT only. Session.usage_percent/usage_window/usage_at = newest usage reading (also < 100); several windows -> higher percentage wins, tie -> primary/first.
SessionRef(agent, session_id, cwd, updated_at, title, path, git_branch?, model?)      # cheap listing entry
# updated_at (Session and SessionRef) = timestamp of the LAST record, not file mtime (mtime only as fallback)
```

Adapter obligations: timestamps RFC 3339 (UTC where the source allows); `text` is plain text
(no JSON blobs); tool `result` truncated to ≤ 20 000 chars; paths repo-relative when under `cwd`;
**never raise on an unknown record** - append to `Session.warnings` and continue; fill
`files_touched` / `test_runs` / `limit_events` using the agent's own tool vocabulary
(docs/formats.md) because only the adapter knows it; do not redact (the pack layer does).

## Contract 2 - handoff pack (`HandoffPack`, `schema_version: "0.1"`)

```
HandoffPack(schema_version, hop_version, created_at, source_agent|None, target_agent|None,
            session_id|None, cwd, parent_pack|None,
            facts: SessionFacts(goal, decisions[], failed_attempts[], next_steps[], open_questions[]),
            git: GitState(is_repo, root, branch, head, upstream, ahead, behind, dirty, status[], diff_stat,
                          diff, diff_truncated, recent_commits[], worktree, error, operation?, withheld_paths[],
                          stashes[GitStash(ref, message, date?, stat)]),
            files_touched[], last_test_run|None, recent_messages[],
            user_messages[UserTurn(turn, text, timestamp?)], latest_instruction: UserTurn|None,
            limit_event|None,
            redactions: RedactionReport(count, kinds{}), warnings[])
```

* `parent_pack`: path of the pack this one continues (multi-hop handoff; the builder inherits
  goal / last test run / constraints from it). `latest_instruction`: the newest user turn that
  changes direction (pause, stop, do not edit, do X instead); when set it overrides older plans and
  is rendered at the top of `## Next steps`. Both are free text and go through `redact_pack`.
* **Project guard:** `load_source_session` refuses (exit 1) a session whose `cwd` is a different
  project (Git worktree root) than `--cwd`. `resume --pack` checks `pack.cwd`. Both `watch` modes
  and MCP `hop_pack` check the session project before packing. Callers can override the checks
  explicitly via `--force` or the MCP `force` argument. Helper: `hop.commands._common.same_project`.
* JSON Schema: `schemas/handoff-pack.schema.json`, **generated** (`python scripts/gen_schema.py`) and
  checked by `tests/test_model.py::test_checked_in_schema_is_current`.
* Markdown rendering: `hop.pack.render_markdown(pack)`; section order is part of the contract
  (agents/skills may rely on these headings). **`## Next steps` is the first section**, then
  `## Goal`, `## Repo state (verified)`, `## Last test run`, `## Files touched in the session`,
  `## User messages` (every user turn, `**Turn N**` + quoted text, budgeted), `## Decisions`, `## Failed attempts (do not repeat)`, `## Open questions`,
  `## Why the handoff happened`, `## Conversation tail` (character-budgeted, user turns kept
  first; it repeats user turns for context). Inside Repo state, `### Stashes` follows
  `### Recent commits` (the order is
  asserted by `tests/test_pack_example.py` / `tests/test_pack_render.py`).
* Compatibility: adding an optional field = minor, allowed with core-owner approval; renaming/removing/retyping
  = bump `SCHEMA_VERSION` and note it in CHANGELOG. Consumers must ignore unknown keys
  (`from_dict` does).
* `git.diff` covers tracked files vs HEAD (staged + unstaged). **Untracked files are listed in `git.status` but their content is not in the diff** (deliberate: size + secret risk). The target agent reads them from disk.
* **Redaction invariant:** every free-text field that can contain tool output or user text passes
  through `redact_pack` before it is written. New free-text fields in the model must be added to `redact_pack` (test `test_redact_pack_covers_all_free_text` guards the known ones).

## Contract 3 - adapters (`hop/adapters/base.py`)

```python
class Adapter(Protocol):
    name: str; display_name: str; implemented: bool
    def detect(self) -> bool                                   # session store exists (cheap)
    def list_sessions(self, cwd: Path | None = None) -> list[SessionRef]   # newest first
    def load(self, session_id: str) -> Session                 # raises SessionNotFound
    def launch(self, pack_path: Path, cwd: Path) -> list[str]  # argv only; never executes
```

* Concrete adapters subclass `BaseAdapter`, are decorated `@register`, and set `implemented = True` once real.
  `hop/adapters/__init__.py` already imports all four modules - **adapter branches never edit it**.
* Constructors take `root: Path | None` (tests pass `tests/fixtures/<agent>/home/...`; production passes `None` and
  the adapter resolves `$HOME` / env overrides: `CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `XDG_DATA_HOME`).
* Read-only: never write to, lock, or migrate an agent's own files. SQLite: `mode=ro`.
* `launch()` delegates to `hop/launch.py` (module F). Adapter owners do **not** implement launching.
* `detect()` default = `root.exists()`; override when that is too coarse (OpenCode creates empty `log/`+`repos/` dirs on first `--version`, so an existing data dir does not imply sessions - check for `opencode.db` or `storage/`).
* Session id resolution: `load()` accepts a full id; adapters may also accept a unique prefix.
* Stubs raise `NotImplementedError` from `list_sessions`/`load`; the CLI turns that into exit code 2 and a clear message.

## Contract 4 - CLI (`hop/cli.py` + `hop/commands/<name>.py`)

Each command module exposes `HELP`, `add_arguments(parser)`, `run(args) -> int`. Core's `cli.py` only
dispatches, so a module owner adds flags in their own command file without touching shared code.
Exit codes: `0` ok · `1` error/bad input · `2` not implemented · `130` interrupted.

| command | status | notes |
|---|---|---|
| `hop pack [--from A --session ID \| --no-session] [--to B] [--out DIR] [--format md\|json\|both] [--stdout] [--no-redact] [--rerun-tests [CMD]] [--rerun-timeout SEC] [--max-tokens N]` | works | always writes `<cwd>/.hop/pack-<ts>.{md,json}` and prints both paths; `--format` only affects `--stdout` |
| `hop resume --to B\|auto [--from A] [--session ID \| --no-session] [--prefer LIST] [--mode interactive\|exec] [--pack FILE] [--dry-run] [--rerun-tests [CMD]] [--rerun-timeout SEC] [--max-tokens N] [-- ARGS]` | works | packs (or reuses `--pack`), then runs the target CLI in `cwd`; `auto` = first installed, non-limited agent in `--prefer` order (default `$HOP_PREFER`) |
| `hop watch [--agent A] [--to B\|auto] [--on-limit prompt\|switch\|pack] [--once] [--log FILE] [--interval S] [--max-hops N] [--cooldown S] [--kill-grace S] [pack/resume flags] [-- CMD]` | works | watches a session (or wraps `-- CMD`) and relays on a usage limit; exit codes per `docs/usage.md` (`--once` changes the code when a limit is seen but not relayed) |
| `hop list [--agent A] [--cwd D \| --all] [--limit N]` | works | `--cwd` defaults to the current directory |
| `hop doctor` | works | CLI on PATH / store present / adapter status |
| `hop mcp [serve\|tools\|config\|install-integrations]` | works | stdio MCP server (module G) |
| `hop install-integrations --agent A\|all [--apply] [--dry-run] [--home DIR]` | works | forwards to `hop.mcp.install` |

## Non-goals (v0.1)

No hosted service, no telemetry, no writing into agents' session stores (we start a **new** session in the
target agent rather than forging a resumable one), no LLM calls by default (an optional summariser may be added
behind a flag by module E, never on by default).

## Security stance

Packs are written to `<repo>/.hop/` (self-ignoring via `.hop/.gitignore`) with default umask; they may contain proprietary diffs -
treat like source. Redaction is best-effort regex (see `hop/pack/redact.py`), not a guarantee; the CLI says so
and `--no-redact` is explicit. Adapters never send data anywhere.
