# Changelog

All notable changes to Hop are documented here. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
versioning: [SemVer](https://semver.org/) (pre-1.0: minor versions may break things). The handoff pack has its own
`schema_version`; renaming/removing/retyping a field bumps it and must be noted here (see CONTRIBUTING.md).

## [Unreleased]

### Documentation
- READMEs (English and Chinese): the benchmark is marked done, with a short summary of the results and a link
  to [bench/README.md](bench/README.md); the benchmark entry was removed from Known gaps.
- READMEs (English and Chinese), benchmark section: the "not distinguishable" conclusion for `hop`, `log-tail`
  and `summary` is now limited to the standard tasks; added the hard-task results (5 tasks, 40 runs:
  `summary` 10/10, `hop` 6/10, `none` 4/10, `log-tail` 4/10), including a real limitation of Hop: its heuristic
  extractor misses requirements buried mid-session that have no cue words such as must/never (t15, t16).
- Usage guides: added a `hop_status` section (states `limit_reached` / `near_limit` / `ok` / `unknown`,
  `warn_percent` default 80 set per call, recovery rules, returned usage fields) and noted that `hop resume`
  prints only the `.md` path while still writing the `.json`.
- Documented `hop watch` (log and wrapper modes, `--on-limit`, exit codes, `--max-hops`, `--cooldown`,
  `HOP_PREFER`, platform limits) and the new `hop resume` options (`--to auto`, `--prefer`, `--mode`, `--pack`,
  `--rerun-tests`, `--rerun-timeout`, `--max-tokens`, `-- AGENT_ARGS`); README support matrix and roadmap updated;
  demo GIF extended with a `hop watch` relay scene.
- READMEs (English and Chinese), benchmark section: added the hard-task round 2 (only `hop` re-run on t15-t19
  with the new pack: 6/10 → 10/10, noisy-session tasks 0/4 → 4/4, mean total tokens 299k → 156k, mean steps
  13.5 → 9.0; `summary` 10/10, `none` 4/10 and `log-tail` 4/10 not re-run), so `hop` is level with `summary`
  on these tasks; the round-1 results and the old pack's missed mid-session requirements are kept as history,
  with the limits of the round-2 comparison. Usage guides: pack format lists the new `User messages` section,
  the `Stashes` subsection, the character-budgeted conversation tail and the JSON key `user_messages`;
  `SOURCE_DATE_EPOCH` added to the environment variables. Removed a stray line from the status block of
  README.zh-CN.md.
- Demo GIF re-recorded at 132 columns with the `cut -c1-98` filters removed, so the `hop watch`
  usage-limit line and the `hop list` row are shown in full; the note saying `hop watch --help` was
  incomplete about `--once` was replaced by a quote of the corrected help text.

### Added
- Session adapters for **Claude Code, Codex CLI, Gemini CLI and OpenCode** (`--from <agent>` session mode of
  `hop pack` / `hop resume`, `hop list`).
- Pack builder: facts extraction (goal, decisions, failed attempts, next steps), last-test-run detection,
  `--rerun-tests`, entropy-based redaction, sensitive-file exclusion, token-budgeted rendering,
  `--max-tokens`.
- `hop list --all` (sessions of every directory); `--cwd` defaults to the current directory.
- `hop watch`: usage-limit detection and relay, log mode and wrapper mode (`-- CMD`), `--on-limit prompt|switch|pack`,
  `--max-hops`, `--cooldown`, `.hop/limits.json`.
- `hop resume`: `--to auto`, `--prefer`, `--mode interactive|exec`, `--pack`, `--rerun-tests`, `--rerun-timeout`,
  `--max-tokens`, extra arguments after `--`.
- MCP server over stdio: `hop mcp [serve|tools|config|install-integrations]` with tools `hop_pack`,
  `hop_list_sessions`, `hop_read_pack`, `hop_status`.
- `hop install-integrations --agent ... [--apply]` for agent skill / slash-command files (dry-run by default).
- Documentation: `README.md` (English) and `README.zh-CN.md`, usage guides `docs/usage.md` /
  `docs/usage.zh-CN.md`, terminal demo (`docs/demo/`, now including the `--from claude` flow), `SECURITY.md`,
  `CODE_OF_CONDUCT.md`, issue / pull-request templates.
- Foundation (core): shared model and JSON Schema (`schema_version` 0.1), CLI, git collector, redactor,
  Markdown/JSON pack renderer, launch argv for the four agents.
- Pack: new `## User messages` section with the user's turns of the session (each turn up to 2,000 characters;
  12,000 characters in total and at most 25% of `--max-tokens`; the earliest and newest turns are kept and
  omitted turns are reported); JSON key `user_messages`.
- Pack: `### Stashes` subsection in `Repo state (verified)` listing `git stash` entries (ref, date, message,
  and a diff stat for the newest 5; no stash diff).
- Redaction: the secret last path segment of Slack incoming-webhook URLs (`hooks.slack.com/services`,
  `/workflows`, `/triggers`) is masked (`slack-webhook`).
- `SOURCE_DATE_EPOCH` (integer seconds since the Unix epoch) pins `created_at` and the timestamps of test
  runs recorded by Hop, for reproducible packs.
- `--force` and a same-project guard: `hop pack` and `hop resume` refuse (exit 1) a session whose `cwd`
  belongs to a different project (git top level) than `--cwd`; `hop resume --pack` refuses a pack whose
  `cwd` belongs to another project; `hop watch` in log mode (adapter polling or `--log FILE`) refuses to
  relay such a session, and prints `No pack written, no fallback agent launched.`. `--force` overrides the check
  in all of these cases (`hop pack`, `hop resume`, `hop resume --pack`, `hop watch`), and each of them
  prints a warning when it continues because of `--force`.
- Latest user instruction (`latest_instruction`): Hop finds the newest user turn that changes direction
  (pause, redirect, or a resume that lifts an earlier pause; Chinese and English wording). It is shown in
  bold at the top of `## Next steps` as `**最新指令 / Latest instruction**`, and older next steps that
  conflict with it are prefixed `[superseded by the latest instruction] ` and moved to the end. Detection is
  heuristic and can miss or misjudge a turn.
- Multi-hop handoffs (`parent_pack`): when a session starts with Hop's own bootstrap prompt, the prompt is
  not treated as the user's goal; the parent pack is the one named in the prompt (if that file is not
  found, nothing is inherited and a warning is added; Hop no longer falls back to the newest
  `pack-*.json` in `<cwd>/.hop/`, which could belong to another task). When the parent pack is read, the
  goal is always the parent's: the session title and later human user turns never replace it. Later
  human turns still go to `User messages`, and a direction change among them (`改做 X`, `instead do X`)
  becomes the latest instruction at the top of `## Next steps` without changing the goal. If the parent
  pack is missing or damaged, or its goal is empty, the goal falls back to the one extracted from this
  session, excluding the bootstrap prompt and a session title derived from it. Inherited
  `next_steps`: if this pack has no latest instruction, a `[superseded by the latest instruction] `
  prefix inherited with them is removed and the formerly demoted steps go back to the front; if an
  instruction is still in force, each such step keeps exactly one prefix. From the parent Hop also
  inherits: decisions and failed attempts (merged and deduplicated, at most 12 each); `last_test_run` only if this
  session has no test result; `next_steps` only if this session has none; and `latest_instruction` until
  this session records a new direction (a pause, a redirect, or an explicit resume); an ordinary
  follow-up question leaves the inherited instruction active.

### Changed
- `hop watch` wrapper mode: a stored session that is stale (older than the start of the wrapped child)
  or unrelated (it does not contain the launch prompt Hop started the wrapped agent with) is now
  discarded before the project check, and the pack is reconstructed from the wrapped output. Previously
  an old session of another project made `hop watch` exit 1. A stored session without a usable timestamp
  is no longer treated as stale. The child start time keeps sub-second precision, and session times are
  compared in UTC; a session timestamp without fractional seconds counts as stale only when its whole
  second ends before the child started.
- Follow-up handoff fixes: a pack given by a relative path to `hop resume --pack` is made absolute, so the
  receiving agent can open it even when it runs in another directory. Both `hop watch` modes and MCP
  `hop_pack` check that the session belongs to the current project (`--force` / MCP `force: true`
  overrides with a warning), `hop watch` also checks Codex `-C` / `--cd` and OpenCode `--dir`
  working-directory overrides before launching, and `hop watch --log FILE` uses the session of that file.
  Multi-hop handoffs inherit only the parent pack named in the launch prompt. A pause is kept across
  handoffs until the user explicitly asks to resume implementation.
- Markdown pack: **`## Next steps` is now the first section**.
- `hop pack` always writes **and prints** both `.md` and `.json`; `--format` only affects `--stdout`.
- Pack: the `Conversation tail` is chosen by a character budget (6,000 characters) instead of a fixed number of
  messages; user turns get the budget first (up to 1,500 characters each), assistant/tool/system messages are
  compressed to 300 characters.
- Pack file names are `pack-<UTC date>T<time>-<microseconds>Z` (microsecond resolution). The `.md` and
  `.json` of a pair are created exclusively (`O_EXCL`); on a name collision a `-2`, `-3`, ... suffix is
  added, so an existing pack is never overwritten. An explicit `stem` passed to the Python API
  `write_pack()` raises `FileExistsError` if either file exists (there is no CLI flag for it).

