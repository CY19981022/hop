# Dev environment & agent CLIs (end-to-end testing)

Checked 2026-12-08 on the dev box (Linux x86_64, Python 3.13 system / 3.12 venv, Node 24.22.1, npm 11.21.1, git 2.47.3, uv).
Nothing was logged in to, no paid accounts were created, no API keys were configured.

## Installability

All four agent CLIs install with plain `npm install` into an isolated prefix (no `-g`, no sudo):

| agent | npm package | version tested | binary | size on disk | `--version` works w/o login |
|---|---|---|---|---|---|
| Claude Code | `@anthropic-ai/claude-code` | 2.1.337 | `claude` (native `bin/claude.exe` via postinstall; Node ≥ 22) | 409 MB | yes |
| Codex CLI | `@openai/codex` | 0.174.0 | `codex` (native binary; Node ≥ 16) | 391 MB | yes (prints a harmless "could not create PATH aliases" warning when `HOME` is under `/tmp`) |
| Gemini CLI | `@google/gemini-cli` | 0.72.1 | `gemini` (Node ≥ 20) | 121 MB | yes |
| OpenCode | `opencode-ai` | 1.19.6 | `opencode` (native binary) | 412 MB | yes |

`scripts/install_agent_clis.sh` installs them into `${HOP_CLI_DIR:-/workspace/hop-agent-clis}/<agent>/node_modules/.bin`
(the current box already has them there) and prints the `PATH` line to use. npm 11 warns that postinstall scripts are
"not yet covered by allowScripts" for claude/gemini/opencode - the binaries still worked in our run; if a fresh install
lacks the native binary, run `npm install-scripts approve <pkg>`.

Always run them against a **throw-away `HOME`** so they cannot touch real sessions:
```bash
export HOP_FAKE_HOME=$(mktemp -d)
HOME=$HOP_FAKE_HOME XDG_DATA_HOME=$HOP_FAKE_HOME/.local/share \
  /workspace/hop-agent-clis/opencode/node_modules/.bin/opencode --version
```

## What each CLI does without credentials (headless, `HOME` = temp dir)

| CLI | command tried | result | e2e use |
|---|---|---|---|
| claude | `claude -p "say hi"` | `Not logged in · Please run /login`, exit 1 | **needs a Claude account** - cannot produce real sessions here. Use fixtures. |
| codex | `codex exec "say hi"` | refuses outside a trusted dir (`--skip-git-repo-check`), and needs `codex login` | **needs an OpenAI/ChatGPT account** for real sessions. |
| gemini | `gemini -p "say hi"` | exit 41: "Please set an Auth method ... GEMINI_API_KEY, GOOGLE_GENAI_USE_VERTEXAI, GOOGLE_GENAI_USE_GCA" | needs an API key (free tier key exists) or Google login. |
| opencode | `opencode run "say hi"` | **works with no login** - answered `hi` through its built-in anonymous free model (`opencode/big-pickle`) and wrote a real session to `opencode.db` | **the only agent we can drive end-to-end for real here**; also the cheapest real-format capture source (`tests/fixtures/opencode/real_capture_1.19.6.json` came from it). Note: it sends the prompt to OpenCode's hosted free model - don't put private content in e2e prompts. |

**Verified real handoff (2026-12-08):** `hop pack --no-session` in a scratch repo, then `opencode run "...read the Hop handoff pack at <path>..."` - OpenCode (anonymous free model) opened `.hop/pack-*.md` with its Read tool and correctly answered the branch and modified file. So the "agent reads a pack file from a prompt" mechanism works against a real agent.

Consequences for the test plan:
1. Adapters for claude/codex/gemini are verified **against fixtures built from documented real formats** (docs/formats.md); the fixture for each is synthetic. Anyone with a real account should drop a captured, scrubbed real session into `tests/fixtures/<agent>/real/` and add a test - this is the main remaining format risk.
2. `hop resume --to opencode` can be exercised for real on this box: the launched TUI needs a terminal, so e2e tests should use `opencode run` style flows or a pty (`script`, `pexpect`), not plain subprocess pipes.
3. `hop resume --to claude|codex|gemini --dry-run` is verifiable everywhere (argv construction, pack file written, bootstrap prompt references the pack path). Flags in `hop/launch.py` were verified with `--help` of these exact versions.

## Gotchas found

- **First run side effects:** merely running `opencode --version` (or the npm postinstall) creates `~/.local/share/opencode/{log,repos}/` - so "data dir exists" does **not** mean "has sessions". `OpenCodeAdapter.detect()` must look for `opencode.db` / `storage/` (module D). `hop doctor` currently reports `found` for that case in the stub.
- Gemini CLI first run creates `~/.gemini/` (settings, `tmp/`); Claude creates `~/.claude/` + `~/.claude.json`; Codex creates `~/.codex/`.
- `codex` warns when `CODEX_HOME` is under `/tmp` ("Refusing to create helper binaries under temporary dir") - cosmetic; use a non-/tmp fake home for e2e to silence it.
- The agent CLIs are 120-410 MB each; CI should cache them or skip e2e (`HOP_E2E` unset).
- Versions drift fast (all four release weekly). Pin the versions in this doc when re-verifying formats and flags.

## Reproduce this check

```bash
scripts/install_agent_clis.sh            # idempotent
scripts/check_agent_clis.sh              # prints version + headless-no-login behaviour for each
```
