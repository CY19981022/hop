---
description: Hand this session off to another agent (claude, gemini, opencode, codex) via Hop
argument-hint: TARGET=<claude|gemini|opencode|codex>
---

Hand off the current coding session with Hop. Arguments: $ARGUMENTS
(the target agent is the first word or `TARGET=...`; the rest are notes for the next agent).

1. Pick the target agent. If it is missing or not one of `claude`, `codex`, `gemini`, `opencode`, ask the user.
2. Build the pack: the Hop MCP tool `hop_pack` (`from_agent="codex"`, `target=<target>`) or
   `hop pack --from codex --to <target> --cwd .`. If session reading fails, fall back to
   `hop pack --no-session --to <target>` and say so.
3. Read the newest `.hop/pack-*.md` (`hop_read_pack`) and summarise for the user: goal, repo state,
   failed attempts, next steps, number of redactions.
4. Tell the user to continue with `hop resume --to <target>` (suggest `--dry-run` first). Do not launch it yourself.

Never paste an unreviewed pack into chat and never commit `.hop/`.
