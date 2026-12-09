# On-disk session formats (research notes)

> Status: **researched 2026-12-08** from the agents' official open-source repos plus third-party
> parsers that were verified against real logs. None of these formats is a documented, stable
> API - every agent can change them in a minor release. Adapters must therefore be **defensive**:
> unknown record types are skipped and recorded in `Session.warnings`, never raised.
> Versions checked: Claude Code 2.1.337, Codex CLI 0.174.0, Gemini CLI 0.72.1, OpenCode 1.19.6.
> Tool-name lists below come from the agents' docs/memory of their source, not an exhaustive audit - adapters should map by name but fall back gracefully.
> OpenCode's SQLite layout was additionally **verified on this box against a real 1.19.6 database** (`tests/fixtures/opencode/real_capture_1.19.6.json`).
> Items marked **(unverified)** are reconstructions that no source confirmed - re-check them
> against a real capture before relying on them. Owners: update this file when you learn more.

All four stores are plain files or SQLite under `$HOME`; adapters open them **read-only** and must
tolerate files that are being appended to (a partial last line) or SQLite in WAL mode.

---

## Claude Code

*Owner: module B  ·  fixtures: `tests/fixtures/claude/`*

- **Location:** `~/.claude/projects/<slug>/<sessionId>.jsonl`; `CLAUDE_CONFIG_DIR` moves the root.
  `<slug>` = the cwd with every `/` replaced by `-` (`/home/dev/acme-todo` → `-home-dev-acme-todo`).
  The encoding is lossy (a literal `-` in a path is indistinguishable) so **never decode the slug**:
  take the real cwd from the `cwd` field inside the records.
- **Subagents:** `<slug>/<sessionId>/subagents/agent-<id>.jsonl` (+ `.meta.json`), all with
  `isSidechain: true`. Not first-class sessions; skip or fold in as tool output.
- **Format:** JSONL, append-only, one object per line, **one line per content block** (an assistant turn
  with text + 2 tool calls = 3 lines sharing `message.id`; count `usage` once per `message.id`).
- **Common fields:** `type`, `uuid`, `parentUuid` (the records form a **tree**: rewinds/resumes create
  branches - the current transcript is the chain from the last record back through `parentUuid`),
  `sessionId`, `timestamp` (RFC 3339), `cwd`, `gitBranch`, `version`, `isSidechain`, `userType`,
  `promptId` (turn id), `slug`.
- **`type` values:** `user`, `assistant`, `system` (`subtype`, e.g. `compact_boundary`,
  `turn_duration`), `summary`, `attachment`, `progress`, `file-history-snapshot`, `queue-operation`,
  `ai-title`, `last-prompt`, `mode`, `permission-mode`. Only `user`/`assistant` carry conversation.
- **`user`:** `message.content` is a **string** for a typed prompt, or an **array** containing
  `tool_result{tool_use_id, content, is_error}` blocks (results arrive as user lines). Siblings of
  `message`: `toolUseResult` (structured metadata: `stdout/stderr` for Bash, `filePath/oldString/
  newString/structuredPatch` for Edit), `sourceToolAssistantUUID`, `isMeta`, `isCompactSummary`.
- **`assistant`:** `message.content[]` blocks `text`, `thinking`, `redacted_thinking`, `tool_use{id,name,input}`;
  `message.model`, `message.usage`, `requestId`.
- **Tool names** (for `FileTouch`/`TestRun` extraction): `Read`, `Edit`, `MultiEdit`, `Write`, `NotebookEdit`,
  `Bash`, `Glob`, `Grep`, `Task`/`Agent`, `WebFetch`, `TodoWrite`, MCP tools as `mcp__<server>__<tool>`.
  File path key is `file_path`.
- **Limit signal (structured, preferred):** a *synthetic* assistant line (`message.model == "<synthetic>"`):
  ```json
  {"type":"assistant","error":"rate_limit","isApiErrorMessage":true,"apiErrorStatus":429,
   "apiError":"usage_limit_reached",
   "quotaLimits":{"status":"rejected","resetsAt":1796640000,"rateLimitType":"five_hour"},
   "message":{"model":"<synthetic>","content":[{"type":"text","text":"You've hit your session limit · resets 5:20pm (Asia/Shanghai)"}]}}
  ```
  `rateLimitType` ∈ `five_hour`, `seven_day`, ...; `resetsAt` = epoch **seconds**. From ~2.1.312 also
  `apiErrorParams.rate_limit_info`. Older versions: text `Claude AI usage limit reached|<epoch>`.
  Other `error` values (`server_error`, `authentication_failed`) are **not** limits. Recovery = next normal assistant line.
  Note: the CLI itself shows this as an ordinary finished turn - process wrappers see exit code 0.
- **Adapter behaviour (module B, `hop/adapters/claude*.py`):**
  - *Current transcript* = walk `parentUuid` from the newest non-sidechain `user`/`assistant` line; a `compact_boundary`
    (`parentUuid: null`) is crossed via `logicalParentUuid`; `isSidechain` lines, rewound branches and `isMeta` lines
    are dropped (abandoned user prompts are counted in `Session.warnings`). Streamed lines sharing `message.id` become
    one assistant `Message`; sibling lines hanging off a tool-use line are re-attached by `message.id`.
    Files without any `uuid` (very old logs) fall back to file order.
  - `tool_result` blocks are matched to `tool_use` by id across *all* records (parallel tool calls put results on sibling
    lines) and stored in `ToolCall.result` (head+tail truncated to 20 000 chars); they never become user messages.
    `Bash` `exit_code` = the `Exit code N` header, else 0 (or `None` when `is_error` and no header).
  - `FileTouch`: `Read`->read, `Edit`/`MultiEdit`/`NotebookEdit`->edit, `Write`->create (`toolUseResult.type == "update"` ->
    edit); from `Bash`: `rm`/`git rm`->delete, `mv`/`git mv`->rename (destination only), `touch`->create, `sed -i`/`> f`/`>> f`->edit.
    Failed (`is_error`) calls are ignored.
  - `TestRun`: Bash commands running pytest / unittest / tox / npm|pnpm|yarn|bun test / jest / vitest / cargo test /
    go test / mvn|gradle test / dotnet test / `make test` ...; counts parsed from pytest, jest, vitest, cargo, go output.
    If the output reports failures but the call reported exit 0, `TestRun.exit_code` is set to 1.
  - `LimitEvent`: synthetic assistant line with `apiError == "usage_limit_reached"`, `error == "rate_limit"`, or the
    legacy `Claude AI usage limit reached|<epoch>` text; `window` = `quotaLimits.rateLimitType` (or
    `apiErrorParams.rate_limit_info`), `resets_at` = `resetsAt` epoch (s or ms) as RFC 3339 UTC.
  - `list_sessions` reads only the first/last 128 KiB of each `slug/<id>.jsonl` (cwd from the `cwd` field; slug is used
    only if a file has no `cwd`); `root=` may be the projects dir, the config dir or a fake `$HOME`.
    `SessionRef.git_branch` = newest `gitBranch`, `SessionRef.model` = newest assistant `message.model` (never
    `<synthetic>`). Empty `*.jsonl` files are listed too, but **after** every file that holds at least one record (so `refs[0]`, the
    "newest session" picked by `hop pack`/`resume`, is never an empty file while a real session exists), and files
    without any record are excluded from `list_sessions(cwd)` (the slug fallback only applies to files with records).
  - `updated_at` (contract v1.1) = timestamp of the last record in the file (list and load agree). When no record has a
    readable timestamp (empty/corrupt file) it falls back to the file mtime as RFC 3339 UTC and `load()` adds
    `"no record timestamp found; updated_at falls back to the file mtime"` to `Session.warnings`
    (`SessionRef` has no warnings field, so listing cannot report it).
  - `detect()` is True only if at least one `slug/<id>.jsonl` exists: a missing root, an empty directory or a store
    with only empty project folders is False.
- **Sources:** [dutchdata/claude-transcript FORMAT.md](https://github.com/dutchdata/claude-transcript/blob/main/FORMAT.md) ·
  [BFriedland/clog SOURCE_FORMATS.md](https://github.com/BFriedland/clog/blob/main/docs/SOURCE_FORMATS.md) ·
  [claude-code-sessions tool-invocation.md](https://github.com/frederick-douglas-pearce/claude-code-sessions/blob/main/reference/tool-invocation.md) ·
  limit record: [dspv/caprock limit.go](https://github.com/dspv/caprock/blob/v0.221.1/internal/ingest/limit.go),
  [getpaseo/paseo#7636](https://github.com/getpaseo/paseo/issues/7636)

## Codex CLI

*Owner: module C  ·  fixtures: `tests/fixtures/codex/`*

- **Location:** `~/.codex/sessions/YYYY/MM/DD/rollout-<YYYY-MM-DDThh-mm-ss>-<thread-uuid>.jsonl`
  (`CODEX_HOME` moves `~/.codex`). Archived: `~/.codex/archived_sessions/`. A reverted thread may have
  `..._<rollout-id>.jsonl`. Legacy: flat `rollout-*.jsonl` directly under `sessions/`, and even older single-object `.json`.
  `.jsonl.zst` exists in newer builds - skip with a warning.
- **Envelope:** every line `{"timestamp": RFC3339, "type": ..., "payload": {...}}`.
  | envelope `type` | payload |
  |---|---|
  | `session_meta` (first line) | `id, timestamp, cwd, originator, cli_version, source, model_provider, git{commit_hash, branch, repository_url}`; forks add `forked_from_id` |
  | `turn_context` | `turn_id, cwd, model, effort, approval_policy, sandbox_policy, summary` |
  | `response_item` | discriminated by `payload.type`: `message` (`role` developer/user/assistant; `content[]` of `input_text`/`output_text`; assistant `phase` commentary/final_answer), `reasoning`, `function_call{name, arguments (JSON string), call_id}`, `function_call_output{call_id, output}`, `custom_tool_call{name, input, call_id, status}` (e.g. `apply_patch`), `custom_tool_call_output`, `local_shell_call` |
  | `event_msg` | by `payload.type`: `user_message{message}`, `agent_message{message}`, `task_started`, `task_complete{last_agent_message}`, `turn_aborted`, `token_count{info, rate_limits}`, `patch_apply_end{changes{path→{type, unified_diff}}, success}`, `error{message, codex_error_info}`, `item_completed` (≥0.147; `FileChange` items), `context_compacted` |
  | `compacted` | `message, replacement_history[]` (context compaction marker) |
- **Gotchas:** (1) `response_item/message` with role `user` also contains injected `<environment_context>`
  and AGENTS.md text - the *real* user prompts are the `event_msg/user_message` records. (2) `function_call_output.output`
  is either a JSON string `{"output": "...", "metadata": {"exit_code": 0, "duration_seconds": 1.9}}` (older) or a
  plain string/array (newer) - handle both. (3) `arguments` is a JSON **string**; shell command is `command: [argv...]`.
  (4) The same text can appear twice (`response_item/message` and `event_msg/agent_message`) - pick one stream.
- **Limit signal:** `event_msg` with `payload.type == "error"` and `codex_error_info == "usage_limit_exceeded"`
  (snake_case, verified in `codex-rs/protocol`), `message` starting `You’ve hit your usage limit.` (curly apostrophe!)
  and ending `Try again at <time>.` / `Try again later.`. `token_count.rate_limits.{primary,secondary}` carry
  `used_percent`, `window_minutes` (primary ≈ 300 = 5 h, secondary ≈ 10080 = weekly) → can *predict* a limit before it hits.
  Exact timestamp format inside `message` is locale-formatted - parse leniently.
- **Resume support:** `codex resume [--last]`, `codex fork`, `codex exec` (non-interactive).
- **How `hop/adapters/codex*.py` reads it (module C):**
  - *Root:* `root=` may be the `sessions/` dir, a `$CODEX_HOME`, or a fake `$HOME`; `archived_sessions/` is searched by `load` only. `list_sessions(cwd)` filters on the first `session_meta.cwd` (never on the path), newest first by the last record timestamp; `load` accepts a full uuid or a unique prefix.
  - *Streams:* user prompts come from `event_msg/user_message` (fallback: `response_item/message` role user), assistant text from `response_item/message` (fallback: `event_msg/agent_message`); injected `<environment_context>`, `<user_instructions>`, `# AGENTS.md instructions for ...`, permissions/collaboration blocks are stripped.
  - *Tools:* `function_call`/`custom_tool_call`/`local_shell_call` are paired with their `*_output` by `call_id`; output decoded from the old JSON form, the new `Process exited with code N` text form, or content-part arrays; `exec_command_end` fills a missing exit code. Results keep the **tail** (<= 20 000 chars).
  - *files_touched:* `apply_patch` (`*** Add/Update/Delete File`, `*** Move to`) - confirmed or corrected by `patch_apply_end.changes`, failed patches are ignored; plus reads from simple `cat/head/tail/nl/sed -n` commands. Shell edits (`sed -i`, redirects) are not inferred.
  - *test_runs:* shell commands whose head is pytest/unittest/tox/npm test/cargo test/go test/make test/... (wrappers like `uv run`, `cd x &&`, `timeout` skipped; `grep pytest` is not a test).
  - *Resume:* a resumed rollout may contain several `session_meta` lines - the first defines id/cwd, the latest wins for branch/version; replayed duplicate lines are dropped; each extra segment adds a warning.
  - *Limits:* `usage_limit_exceeded` (or the text) -> `LimitEvent`; `window`/`resets_at` come from the nearest `token_count.rate_limits` window at >= 100 % (`resets_in_seconds`/`resets_at`), otherwise from the `try again at` text (locale time, assumed local tz, with a warning). A `token_count` at >= 100 % without a following error is also reported; < 100 % never is.
  - *`LimitEvent.used_percent`:* the percentage of the exhausted `token_count.rate_limits` window (predicted event and the error that confirms it); `None` when no nearby snapshot exists. The percentage is **not** repeated in `message`.
  - *`SessionRef.git_branch` / `model`:* from `session_meta.git.branch` and `turn_context.model` (later resumed segments win, like `load`); listing reads only the first 128 KiB / last 64 KiB (whole file if smaller); `None` when absent.
  - *`updated_at`* (list and load) = timestamp of the last record; file mtime only when no record timestamp can be read (empty file / garbage only), with a warning in `load`.
  - *Fixtures:* the resumed+corrupted rollout lives under `tests/fixtures/codex/home/.codex/sessions/2026/12/08/`.
  - *Backward scans:* listing finds `updated_at`, and the newest `git_branch`/`model`, by walking the file backwards in 64 KiB blocks (lines cut by block boundaries are stitched), so a >64 KiB last line does not cause an mtime fallback; the tail scan stops when it meets the head region (first 128 KiB) - together they cover the whole file only when needed for `updated_at`, and it only reads the whole file when no record has a timestamp.
  - *`Session.usage_percent` / `usage_window` / `usage_at`:* `usage_at` = RFC 3339 timestamp of that newest `token_count` record (epoch numbers converted to UTC `Z`; `None` if the record has no valid timestamp or there is no snapshot). It refers to the newest `token_count.rate_limits` snapshot; of its windows the one with the highest `used_percent` (ties -> primary), also when < 100 %. Values are clamped to [0, 100] (`clamp_percent`); negative / NaN / inf / non-numeric -> `None`. `LimitEvent` stays for limit hits only (>= 100 % or `usage_limit_exceeded`).
- **Sources:** [openai/codex `rollout/src/recorder.rs`](https://github.com/openai/codex/blob/main/codex-rs/rollout/src/recorder.rs) ·
  [`protocol/src/error.rs`](https://github.com/openai/codex/blob/main/codex-rs/protocol/src/error.rs) ·
  [`protocol/src/protocol.rs`](https://github.com/openai/codex/blob/main/codex-rs/protocol/src/protocol.rs) ·
  [janole/session-bandit format-codex.md](https://github.com/janole/session-bandit/blob/main/docs/format-codex.md) ·
  [daymade codex_rollout_format.md](https://github.com/daymade/claude-code-skills/blob/main/daymade-claude-code/read-codex-history/references/codex_rollout_format.md)

## Gemini CLI

*Owner: module D  ·  fixtures: `tests/fixtures/gemini/`*

- **Location:** `~/.gemini/tmp/<project>/chats/session-<YYYY-MM-DDThh-mm>-<sessionId first 8>.json` (legacy) or `.jsonl` (current; legacy files get migrated).
  `<project>` is a slug (older: the sha256 hex of the cwd). `~/.gemini/projects.json` maps `{"projects": {"<cwd>": "<slug>"}}`.
  Each project dir also has `.project_root` (the resolved cwd), `logs.json` (user prompts only, not a transcript).
  Subagent chats: `chats/<parentSessionId>/<id>.jsonl`.
  The session's `projectHash` = sha256(cwd) is what `--list-sessions` / `--resume` filter on; the slug is not authoritative.
- **Legacy `.json`:** one JSON object rewritten in full each turn:
  `{sessionId, projectHash, startTime, lastUpdated, kind: "main"|"subagent", summary?, directories?, messages: [...]}`.
- **Modern `.jsonl` (append-only):** line 1 = metadata `{sessionId, projectHash, startTime, lastUpdated, kind}`; then one record per line. Replay rules
  (from `ChatRecordingService`): a record with an `id` **adds or replaces** that message; `{"$set": {...}}` merges into metadata
  (and `$set.messages` replaces all messages); `{"$rewindTo": "<messageId>"}` deletes that message and everything after it;
  `{"$patch": {"id", "content"?, "toolCalls": [{"id","result"}]}}` patches an earlier message. A naive reader that ignores `$rewindTo` will resurrect undone messages.
- **Message:** `{id, timestamp, type: "user"|"gemini"|"info"|"error"|"warning", content, displayContent?}`.
  `content` is **polymorphic**: an array of `{text}` parts for user messages, a bare string for `gemini`.
  `gemini` messages add `model`, `tokens{input,output,cached,thoughts,tool,total}`, `thoughts[{subject,description,timestamp}]`,
  and `toolCalls[{id, name, args, result[{functionResponse{id,name,response{output}}}], status, timestamp, displayName, description, agentId?}]`.
  Tool calls hang off the model message (not inline parts); `result` can be `null` while pending.
- **Tool names:** `run_shell_command` (`args.command`), `read_file`, `read_many_files`, `write_file`, `replace` (`file_path`, `old_string`, `new_string`),
  `list_directory`, `glob`, `search_file_content`/`grep`, `web_fetch`, `google_web_search`, `save_memory`. Shell output is wrapped text
  (`Command: ...\nOutput: ...\nExit Code: N`) - parse the exit code out of it.
- **Limit signal:** `error` message whose text contains `RESOURCE_EXHAUSTED` / `exhausted your capacity on this model` /
  `exhausted your daily quota on this model` / `Quota exceeded` (classified as `TerminalQuotaError` in `googleQuotaErrors.ts`; the CLI may
  auto-fallback to a flash model first). The exact record shape of the error message in the log is **(unverified)** - the fixture is a reconstruction.
- **Resume support:** `gemini --resume latest|<index>`; `-i "<prompt>"` runs a prompt and stays interactive.
- **Adapter notes (module D, verified against the bundled gemini-cli 0.72.1 source):**
  - Replay order of checks in `createJsonlRecordAccumulator`: `$rewindTo` → `$patch` → record with string `id` (add/replace in place) → `$set` → metadata line (`sessionId`+`projectHash`).
    An **unknown `$rewindTo` id clears the whole transcript**. `$patch` also accepts `updates: [{id, content?, toolCalls?}]`, `removeIds: [...]`, `orderIds: [...]`.
  - Project dir → cwd: `Storage` → `ProjectRegistry.getShortId(cwd)`; `<GEMINI_CLI_HOME or $HOME>/.gemini/projects.json` is `{projects: {<resolved cwd>: <slug>}}`, and each slug dir under `tmp/` (and `history/`) has a `.project_root` marker holding the owner cwd (used to detect slug collisions). Hop uses marker → `projects.json` → `projectHash == sha256(cwd)`.
  - `GEMINI_CLI_HOME` replaces `$HOME` (store = `$GEMINI_CLI_HOME/.gemini/tmp`).
  - Sessions with only the metadata line (no user/gemini message) are hidden from `hop list`; subagent logs (`kind: "subagent"`, `chats/<parent>/<id>.jsonl`) are loadable but not listed.
  - Hop maps `thoughts[]` → a `thinking` message, `error` records → `kind: error|limit`, `info|warning` → `system`; shell `Exit Code: N` is parsed from the wrapped output.
- **Sources:** [`chatRecordingTypes.ts`](https://github.com/google-gemini/gemini-cli/blob/main/packages/core/src/services/chatRecordingTypes.ts) ·
  [`chatRecordingService.ts`](https://github.com/google-gemini/gemini-cli/blob/main/packages/core/src/services/chatRecordingService.ts) ·
  [PR #23749 JSONL migration](https://github.com/google-gemini/gemini-cli/pull/23749) ·
  [sageox/ox session.go](https://github.com/sageox/ox/blob/v0.28.0/cmd/ox-adapter-gemini/session.go) (verified vs 68 real files) ·
  [central-mcp gemini-session-research](https://central-mcp.org/architecture/gemini-session-research.html) ·
  [`googleQuotaErrors.ts`](https://github.com/google-gemini/gemini-cli/blob/main/packages/core/src/utils/googleQuotaErrors.ts)

## OpenCode

*Owner: module D  ·  fixtures: `tests/fixtures/opencode/` (`build_db.py` generates the SQLite form)*

Three storage generations - **detect which exists; if `opencode.db` exists read only it** (the old tree is often left behind after migration, reading both double-counts).

1. **SQLite (≥ 1.2.0, current):** `~/.local/share/opencode/opencode.db` (`XDG_DATA_HOME` respected; `opencode debug paths db` prints the path; `OPENCODE_DB` overrides;
   release channels may use `opencode-<channel>.db`). WAL mode → open with `mode=ro` + `PRAGMA query_only=1`, tolerate `-wal`/`-shm` siblings and a busy writer.
   - `session(id, project_id, parent_id, slug, directory, path?, title, version, share_url, summary_*, cost, tokens_*, agent, model JSON, time_created, time_updated, time_compacting, time_archived)`
     - `directory` = cwd; `parent_id` ≠ NULL → subagent session; times are unix **milliseconds**.
   - `message(id, session_id, time_created, time_updated, data JSON)`, `part(id, message_id, session_id, time_created, time_updated, data JSON)` -
     `data` is the legacy per-file JSON **without** `id`/`sessionID`/`messageID` (those are columns). Newer builds add `session_message` / `session_input` tables (v2 event log) - ignore, tolerate.
   - `project(id, worktree, vcs, ...)`, `todo(...)`.
2. **JSON tree (< 1.2):** `~/.local/share/opencode/storage/{project/<id>.json, session/<projectID>/<sessionID>.json, message/<sessionID>/<msgID>.json, part/<msgID>/<partID>.json}`.
3. **Oldest:** `storage/session/info/ses_*.json` + `storage/session/message/**` with parts inline.

- **Verified on real 1.19.6 capture:** `project_id` is `"global"` for a non-git directory (a git root-commit hash otherwise); `session.path` is the cwd relative to the project; `session.model` is `{id, providerID, variant}`; `session.permission` is a JSON ruleset; user message `data` = `{role, time{created}, agent, model{providerID, modelID}, summary{diffs[]}}`; assistant `data` additionally has `tokens.total` and `parentID`; part types seen: `text`, `step-start`, `step-finish`. Extra tables exist (`event`, `event_sequence`, `session_message`, `session_input`, `session_context_epoch`, `account`, `credential`, ...) - **never read `credential`/`account`**.
- **Message `data`:** user `{role:"user", time:{created}, agent, model{providerID, modelID}}` (the prompt text is in `text` **parts**, not on the message);
  assistant `{role:"assistant", mode, agent, path{cwd,root}, cost, tokens{input,output,reasoning,cache{read,write}}, modelID, providerID, time{created, completed?}, finish, parentID, error?}`.
  Aborted turns lack `time.completed` or carry `error.name == "MessageAbortedError"`.
- **Part `data.type`:** `text`, `reasoning`, `tool`, `step-start`, `step-finish`, `patch`, `file`, `agent`, `subtask`.
  Tool part: `{type:"tool", tool, callID, state:{status: pending|running|completed|error, input, output, title, metadata, time{start,end}, error?}}`.
  Tool names are lowercase: `read`, `edit`, `write`, `bash`, `grep`, `glob`, `list`, `task`, `webfetch`, `todowrite`; file key is `filePath`; result sits on the same part (no separate result record).
- **Limit signal:** assistant message `error` = `{name: "APIError", data: {message, statusCode: 429, isRetryable, ...}}` (provider-dependent text; no universal wording since it proxies many providers).
  Treat `statusCode == 429` or "rate limit"/"usage limit" in `error.data.message` as a limit **(shape per OpenCode's `MessageV2.APIError`; the fixture text is invented)**.
- **Resume support:** `opencode --continue`, `--session <id>`, `--fork`, `--prompt "<text>"`; `opencode run "<msg>"` (non-interactive); `opencode export [sessionID]` / `import <file>` as a supported JSON export path (could be a more stable read interface than raw SQL).
- **Adapter notes (module D):**
  - **Second real capture** (`tests/fixtures/opencode/real_capture_tools_1.19.6.json`, 1.19.6, anonymous free model, throw-away `HOME`, synthetic prompts): completed `bash` tool state = `{status, input{command}, output, metadata{output, exit, truncated}, title, time{start,end}}`; failed `read` = `{status:"error", input, error, time}` (**no `output`**, error text in `state.error`); `write` metadata has `exists` (false for a new file) → Hop maps it to `create`/`edit`; `edit` metadata has `diff`/`filediff`. Real `time_created` of parts is monotonic; Hop orders by `(time_created, id)`.
  - Hop reads **only** `session`, `message`, `part` (columns discovered with `PRAGMA table_info`, so schema drift only drops optional fields). DB sessions and legacy-tree sessions are de-duplicated by id (DB wins; legacy-only ids are still listed). `OPENCODE_DB` (absolute, or relative to the data dir) and release-channel `opencode-*.db` are honoured.
  - `detect()` is true only when a session row (db) or `storage/session/*/ses_*.json` exists - empty `log/` + `repos/` dirs, an empty `opencode.db`, or a db with no sessions are *not* a store.
  - `apply_patch` (`patchText`: `*** Add|Update|Delete File:` / `*** Move to:`) and `patch` parts are mapped to `files_touched`; `metadata.files[{filePath,type}]` is preferred when present **(unverified shape)**.
- **Sources:** [anomalyco/opencode `session/sql.ts`](https://github.com/anomalyco/opencode/blob/b6478dce/packages/core/src/session/sql.ts) ·
  [repowise-dev/skiplevel schema-notes-opencode.md](https://github.com/repowise-dev/skiplevel/blob/main/docs/schema-notes-opencode.md) ·
  [tenequm/pond opencode.rs](https://github.com/tenequm/pond/blob/cf938de6/packages/pond/src/adapter/opencode.rs) ·
  [Traice: where OpenCode stores sessions](https://traice.market/learn/where-opencode-stores-sessions/) ·
  [opencode CLI docs](https://opencode.ai/docs/cli/)

---

## Launch flags (verified with `--help` on the installed CLIs)

| agent | interactive with initial prompt | resume own session | non-interactive |
|---|---|---|---|
| claude 2.1.337 | `claude "<prompt>"` | `claude --resume <id>` / `-c` | `claude -p "<prompt>"` |
| codex 0.174.0 | `codex "<prompt>"` | `codex resume [--last]` / `codex fork` | `codex exec "<prompt>"` |
| gemini 0.72.1 | `gemini -i "<prompt>"` | `gemini --resume latest\|N` | `gemini -p "<prompt>"` |
| opencode 1.19.6 | `opencode --prompt "<prompt>"` | `opencode -c` / `-s <id>` | `opencode run "<msg>"` |

## Limit signals (summary)

| agent | structured (prefer) | text (fallback) |
|---|---|---|
| claude | session JSONL: `apiError=="usage_limit_reached"`, `quotaLimits{rateLimitType,resetsAt}` | `You've hit your (session\|weekly\|5-hour) limit · resets <t> (<tz>)` |
| codex | rollout `event_msg` `error` w/ `codex_error_info=="usage_limit_exceeded"`; `token_count.rate_limits` for prediction | `You’ve hit your usage limit. ... Try again at <t>.` |
| gemini | `error` message type in chat log | `RESOURCE_EXHAUSTED`, `exhausted your capacity/daily quota on this model` |
| opencode | assistant `error.data.statusCode == 429` | provider-specific |
