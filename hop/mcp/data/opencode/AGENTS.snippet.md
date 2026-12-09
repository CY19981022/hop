## Hop handoff

When the user says you are out of usage/quota, asks to continue in another agent (claude, gemini,
opencode), or wants a session summary another agent can pick up, use Hop:

- MCP tools (if the `hop` server is connected): `hop_status` (states: limit_reached / near_limit / ok / unknown; `near_limit` = newest session usage reading >= `warn_percent`, default 80; returns `used_percent`, `usage_window`, `usage_at`; a later reading below 100% clears an earlier limit), `hop_pack`, `hop_read_pack`, `hop_list_sessions`.
- CLI fallback: `hop pack --from opencode --to <target> --cwd .`, then `hop resume --to <target> --dry-run`.
- Read the generated `.hop/pack-*.md` and summarise it for the user (goal, repo state, failed attempts, next steps).
- Never paste an unreviewed pack into chat, never commit `.hop/`, and do not launch the other agent unless asked.
