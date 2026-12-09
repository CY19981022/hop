---
name: hop
description: Hand off the current coding session to another agent (Claude Code, Codex CLI, Gemini CLI, OpenCode) with a verified, secret-redacted state pack. Use when the user says the agent is out of usage/quota or hit a rate limit, asks to "continue in codex/claude/gemini/opencode", switch agents, or wants a session summary another agent can pick up.
---

# Hop handoff

Hop turns the current repo state plus this agent's session into a **handoff pack** (`.hop/pack-*.md`
and `.json`): goal, decisions, failed attempts, next steps, verified `git status`/`diff`, the last test
run, with secrets redacted. Another agent reads it and continues in the same worktree.

## Preferred: Hop MCP tools (when the `hop` MCP server is connected)

1. `hop_status` with `agent=<this agent>` - has this agent hit a usage limit (`limit_reached`), or is it close (`near_limit`: the newest usage reading of the session is at or above `warn_percent`, default 80)? The result includes `used_percent`, `usage_window` and `usage_at` (time of the reading). A reading taken after a recorded limit and below 100% counts as recovered; a reading older than the newest limit event is ignored. Without usage percentages in the log it cannot warn early.
2. `hop_pack` with `from_agent=<this agent>` and `target=<next agent>` - writes the pack, returns paths and a summary.
   Omit `from_agent` for a repo-only pack (git state, no session).
3. `hop_read_pack` - read the newest pack back; tell the user what it contains (goal, repo state, failed attempts, next steps).
4. `hop_list_sessions` - list recent sessions per agent if the user wants a specific one (`session_id`).

## Fallback: the `hop` CLI

- Build a pack: `hop pack --from <this-agent> --to <target> --cwd .` (repo-only: `hop pack --no-session`).
- Read the newest `.hop/pack-*.md`.
- Continue elsewhere: `hop resume --to <target>` (add `--dry-run` to preview the launch command first).

## Rules

- Agent names are exactly: `claude`, `codex`, `gemini`, `opencode`.
- Never paste a pack into chat if it reports redactions you did not review. Redaction is best-effort.
- Packs may contain proprietary diffs: never commit `.hop/` (it ignores itself) and never send it to a third party.
- Untracked files are listed in the pack but their content is not; the receiving agent must read them from disk.
- After the handoff the receiving agent should re-verify with `git status` and `git diff`.
- Do not launch the other agent yourself unless the user asked; offer `hop resume --to <target> --dry-run` first.
