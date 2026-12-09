# Extra Claude Code fixtures (module B)

Synthetic sessions, invented content. They are stored as `<slug>/<id>.jsonl.txt` (not `.jsonl`) so the
cross-agent `tests/test_fixtures.py` (which expects exactly one `*.jsonl` below `tests/fixtures/claude`)
keeps passing; `tests/test_adapter_claude.py` copies them into a temp `projects/` dir as `.jsonl`.

| id prefix | cwd | what it exercises |
|---|---|---|
| `fork0001` | /home/dev/acme-todo | rewind (abandoned branch), parallel tool calls whose results hang off sibling lines, `turn_duration`, `ai-title` |
| `comp0001` | /home/dev/other-proj | `compact_boundary` (`parentUuid: null` + `logicalParentUuid`), `isCompactSummary`, sidechain record, image block, block-list `tool_result`, `Write` create |
| `brok0001` | /home/dev/acme-todo | blank/garbage/non-object lines, unknown record + block types, slash command, `isMeta`, `<system-reminder>`, redacted thinking, `rm`/`mv`/`touch`/`sed -i`/redirect, npm/pytest runs, orphan tool_use, API error, truncated last line (no trailing newline) |
| `lega0001` | /home/dev/legacy-proj | pre-tree format (no `uuid`), `summary` record, legacy `Claude AI usage limit reached\|<epoch>` text |
| `long0001` | /home/dev/acme-todo | 1199-line pytest output (> 20 000 chars) and a ~16 000 char prompt |
| `empt0001` | - | zero-byte file |
