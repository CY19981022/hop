---
description: Hand this session off to another agent (codex, gemini, opencode, claude) via Hop
argument-hint: <codex|gemini|opencode|claude> [notes]
allowed-tools: Bash(hop:*), Bash(git status:*), Bash(git diff:*), Read
---

Hand off the current coding session with Hop. Arguments: `$ARGUMENTS`
(first word = target agent, the rest = extra notes for the next agent).

1. Pick the target agent from the arguments. If it is missing or not one of `claude`, `codex`,
   `gemini`, `opencode`, ask the user which one.
2. Build the pack. Prefer the Hop MCP tool `hop_pack` (`from_agent="claude"`, `target=<target>`);
   otherwise run `hop pack --from claude --to <target> --cwd .`. If session reading fails, fall back to
   a repo-only pack (`hop pack --no-session --to <target>`) and say so.
3. Read the pack (`hop_read_pack`, or the newest `.hop/pack-*.md`) and summarise for the user in a few
   lines: goal, repo state, failed attempts, next steps, and the number of redactions.
4. Tell the user how to continue: `hop resume --to <target>` (suggest `--dry-run` first). Do not launch it yourself.

Follow the `hop` skill rules: never paste unreviewed packs into chat, never commit `.hop/`.
