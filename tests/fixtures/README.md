# Test fixtures

One synthetic session per agent, all telling the **same story** so adapters can be compared
side by side: in `/home/dev/acme-todo` the agent runs `pytest` (1 failed, 14 passed), edits
`todo/parser.py`, re-runs the tests (still 1 failed), peeks at the environment (which leaks a
fake `AKIAIOSFODNN7EXAMPLE` key and `DATABASE_PASSWORD=...` - used to test redaction), and then
hits a usage limit.

Each `<agent>/home/` is a fake `$HOME`; point `HOME` (and `CLAUDE_CONFIG_DIR`, `CODEX_HOME`,
`XDG_DATA_HOME` if set) at it or pass `root=` to the adapter constructor.

| agent | file(s) | notes |
|---|---|---|
| claude | `home/.claude/projects/-home-dev-acme-todo/<uuid>.jsonl` | one JSONL line per content block; synthetic `rate_limit` line with `quotaLimits` |
| codex | `home/.codex/sessions/2026/12/07/rollout-...jsonl` | `session_meta`, `turn_context`, `response_item`, `event_msg`; `apply_patch` custom tool call; `error` + `turn_aborted` |
| gemini | `home/.gemini/tmp/<sha256(cwd)>/chats/session-*.json` (legacy single object) and `*.jsonl` (modern append-only: metadata line, messages, `$rewindTo`, `$patch`, `$set`) | plus `logs.json`, `.project_root`, `projects.json` |
| opencode | `home/.local/share/opencode/storage/{project,session,message,part}/**.json` (legacy tree) | `build_db.py` builds the modern `opencode.db` SQLite form from it |

**Provenance:** structure follows the formats documented in `docs/formats.md` (sources linked
there); all content is invented. Fields marked *unverified* in that document (e.g. the exact Codex
usage-limit `error` event and Gemini/OpenCode limit texts) are plausible reconstructions - replace
them with a captured real sample when one is available.

Ownership: each adapter owner owns `tests/fixtures/<their agent>/`. Module H owns cross-agent
benchmark fixtures under `bench/`.
