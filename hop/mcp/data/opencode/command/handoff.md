---
description: Hand this session off to another agent (claude, codex, gemini) via Hop
---

Hand off the current coding session with Hop. Arguments: $ARGUMENTS
(first word = target agent: `claude`, `codex`, `gemini` or `opencode`; the rest = notes for the next agent).

1. If the target is missing or invalid, ask the user which agent to hand off to.
2. Build the pack: the Hop MCP tool `hop_pack` (`from_agent="opencode"`, `target=<target>`) or
   `hop pack --from opencode --to <target> --cwd .`. If session reading fails, fall back to
   `hop pack --no-session --to <target>` and say so.
3. Read the newest `.hop/pack-*.md` (`hop_read_pack`) and summarise for the user: goal, repo state,
   failed attempts, next steps, number of redactions.
4. Tell the user to continue with `hop resume --to <target>` (suggest `--dry-run` first). Do not launch it yourself.

Never paste an unreviewed pack into chat and never commit `.hop/`.
