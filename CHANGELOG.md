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

### Changed
- Markdown pack: **`## Next steps` is now the first section**.
- `hop pack` always writes **and prints** both `.md` and `.json`; `--format` only affects `--stdout`.
- Pack: the `Conversation tail` is chosen by a character budget (6,000 characters) instead of a fixed number of
  messages; user turns get the budget first (up to 1,500 characters each), assistant/tool/system messages are
  compressed to 300 characters.

