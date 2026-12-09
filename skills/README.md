# Agent integration files (module G)

Source of truth for what `hop install-integrations` installs. `hop/mcp/data/` is a byte-identical
mirror (so a pip-installed wheel can install too); `tests/test_skills_files.py` fails if they drift -
after editing here run `rsync -a --exclude README.md skills/ hop/mcp/data/` (or `cp -r`).

| agent | files (relative to the agent's user config dir) | source here |
|---|---|---|
| Claude Code (`~/.claude`) | `skills/hop/SKILL.md`, `commands/handoff.md` (`/handoff`) | `hop/SKILL.md`, `claude/commands/handoff.md` |
| Codex CLI (`~/.codex`) | `skills/hop/SKILL.md`, `prompts/handoff.md` (`/prompts:handoff`), `AGENTS.md` (marked block) | `hop/SKILL.md`, `codex/prompts/handoff.md`, `codex/AGENTS.snippet.md` |
| Gemini CLI (`~/.gemini`) | `extensions/hop/{gemini-extension.json,GEMINI.md,commands/handoff.toml}` (`/handoff`, registers the MCP server) | `gemini/**` |
| OpenCode (`~/.config/opencode`) | `skill/hop/SKILL.md`, `command/handoff.md` (`/handoff`), `AGENTS.md` (marked block) | `hop/SKILL.md`, `opencode/command/handoff.md`, `opencode/AGENTS.snippet.md` |

```bash
hop install-integrations --agent claude            # dry-run: shows what would be written
hop install-integrations --agent claude --apply    # writes; differing existing files are backed up first
hop mcp config                                     # how to register `hop mcp` with each agent
```

Until `install-integrations` is registered as a top-level command use `hop mcp install-integrations ...`.
Gemini alternative: `gemini extensions install <repo>/skills/gemini`.
