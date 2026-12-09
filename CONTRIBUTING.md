# Contributing to Hop

Hop is built by ~9 people/agents in parallel. The layout is designed so that **each module owns a disjoint set
of files** - if you stay inside yours, merges are conflict-free. Read `docs/ARCHITECTURE.md` first.

## Setup

```bash
git clone <repo> && cd hop
uv venv .venv && uv pip install -e ".[dev]"      # or: python -m venv .venv && pip install -e ".[dev]"
.venv/bin/pytest && .venv/bin/ruff check . && .venv/bin/ruff format --check .
```

Python ≥ 3.10, **zero runtime dependencies** (stdlib only) - do not add one without core-owner sign-off.

## Parallel workflow (one git worktree per module)

```bash
git worktree add ../hop-wt/B-claude -b feat/claude              # B-I worktrees are already created, see the table
cd ../hop-wt/B-claude && uv venv .venv && uv pip install -e ".[dev]"
```

| module | worktree | branch |
|---|---|---|
| A core (model + CLI) | `hop/` (main) | `main` |
| B claude adapter | `hop-wt/B-claude` | `feat/claude` |
| C codex adapter | `hop-wt/C-codex` | `feat/codex` |
| D gemini + opencode adapters | `hop-wt/D-gemini-opencode` | `feat/gemini-opencode` |
| E pack builder | `hop-wt/E-pack` | `feat/pack` |
| F resume launcher + watch/limits | `hop-wt/F-resume-watch` | `feat/resume-watch` |
| G MCP server + skills | `hop-wt/G-mcp-skills` | `feat/mcp-skills` |
| H benchmark + fixtures | `hop-wt/H-bench` | `feat/bench` |
| I docs / README (中英) / demo | `hop-wt/I-docs` | `feat/docs` |

Rebase on `main` before opening a PR (`git rebase main`); keep PRs to your module; every PR must keep
`pytest`, `ruff check`, `ruff format --check` green. Commit style: `<module>: <imperative summary>` (e.g. `claude: parse tool_result blocks`).

## Ownership map (files each module may edit)

**A - core (model + CLI)** - the only module allowed to change shared contracts
- `hop/__init__.py`, `hop/__main__.py`, `hop/model.py`, `hop/cli.py`
- `hop/commands/__init__.py`, `hop/commands/_common.py`, `hop/commands/list.py`, `hop/commands/doctor.py`
- `hop/adapters/base.py`, `hop/adapters/__init__.py`
- `schemas/handoff-pack.schema.json`, `scripts/gen_schema.py`
- `scripts/check_sdist.py` (builds the sdist, unpacks it and runs pytest inside it)
- `pyproject.toml`, `.gitignore`, `LICENSE`, `CONTRIBUTING.md`, `docs/ARCHITECTURE.md`, `.github/`
- `tests/conftest.py`, `tests/test_model.py`, `tests/test_adapters.py`, `tests/test_cli.py`

**B - Claude adapter**
- `hop/adapters/claude.py` (+ helpers named `hop/adapters/claude_*.py`)
- `tests/test_adapter_claude.py`, `tests/fixtures/claude/**`

**C - Codex adapter**
- `hop/adapters/codex.py` (+ `hop/adapters/codex_*.py`)
- `tests/test_adapter_codex.py`, `tests/fixtures/codex/**`

**D - Gemini + OpenCode adapters**
- `hop/adapters/gemini.py`, `hop/adapters/opencode.py` (+ `gemini_*.py`, `opencode_*.py`)
- `tests/test_adapter_gemini.py`, `tests/test_adapter_opencode.py`, `tests/fixtures/gemini/**`, `tests/fixtures/opencode/**`

**E - pack builder**
- `hop/pack/**` (git, facts, tests_detect, redact, render, builder), `hop/commands/pack.py`
- `tests/test_git_collector.py`, `tests/test_redact.py`, `tests/test_render_and_build.py`, `tests/test_pack_*.py`
- `scripts/gen_pack_example.py`, `docs/examples/**`

**F - resume launcher + watch/limit detection**
- `hop/launch.py`, `hop/limits.py`, `hop/commands/resume.py`, `hop/commands/watch.py`
- `tests/test_limits.py`, `tests/test_resume_*.py`, `tests/test_watch_*.py`, `tests/f_resume_watch_support.py`

**G - MCP server + skills**
- `hop/mcp/**`, `hop/commands/mcp.py`, `skills/**`
- `tests/test_mcp_*.py`, `tests/test_skills_*.py`
- may add an optional-dependency group under `[project.optional-dependencies].mcp` via a one-line request to A.

**H - benchmark + fixtures**
- `bench/**`, `tests/test_bench_*.py`, `tests/fixtures/README.md` (cross-agent scenarios live in `bench/`)

**I - docs / README (中英) / demo**
- `README.md`, `README.zh-CN.md`, `SECURITY.md`, `CODE_OF_CONDUCT.md`, `docs/**` **except** `docs/ARCHITECTURE.md` (A), `docs/formats.md` (adapter owners B/C/D append to their own section only), `docs/dev-env.md` (H)
- `docs/demo/**`, `CHANGELOG.md`

Shared-but-sectioned: `docs/formats.md` - B edits only the *Claude Code* section, C *Codex CLI*, D *Gemini CLI* and *OpenCode*.

## The shared-contract rule

> `hop/model.py`, `hop/adapters/base.py`, the CLI dispatcher, the schema, and `pyproject.toml`
> change **only through the core owner (A).**

Need a new field, flag, dependency, or protocol method? Open an issue/PR titled
`contract: <what and why>` containing the exact diff you want; A reviews, merges to `main`,
regenerates the schema, and everyone rebases. Until it lands, work around it locally
(e.g. keep the extra data in `Session.warnings` or a module-private dict) - don't fork the contract.
Additive optional fields are cheap and usually approved within a day; renames/removals bump `SCHEMA_VERSION`.

Why this matters: `model.py` is imported by every module; two branches editing it is the one guaranteed
conflict, and the generated schema file must always match it.

## Contract notes (v1.1)

- `SessionRef.updated_at` and `Session.updated_at` are the timestamp of the session's **last record**, not the file
  mtime (mtime only as a fallback when no record timestamp is readable).
- `LimitEvent` only represents an actual limit **hit**. Its `used_percent` (optional) is clamped to [0, 100] by the
  model (values > 100 -> 100; negative / non-numeric / NaN -> `None`).
- `Session.usage_percent` / `Session.usage_window` (optional): the newest usage reading in the session, **also when
  it is below the limit** (e.g. Codex `rate_limits.used_percent`). `usage_window` is the adapter's window name
  (primary/secondary/5h/weekly...). Use these for "approaching the limit" warnings.
- `Session.usage_at` (optional, RFC 3339): time of the `usage_percent` reading.
- Several windows: `usage_percent` is the reading of the window with the **higher** percentage; on a tie take
  `primary` (or the first window). `usage_window` records the window that was taken.
- Resume/fork info stays in `Session.warnings` for now.
- Command names may contain hyphens (`install-integrations` -> module `hop/commands/install_integrations.py`).

## Interface hand-offs between modules

- Adapters (B/C/D) → E: you deliver a `Session` with `files_touched`, `test_runs`, `limit_events` filled using the agent's own tool names. E never parses agent-native records.
- E → F, G: `hop.pack.build_pack(cwd, session, target=...)` and `write_pack(...)` are the only entry points others may call.
- F → adapters: `launch()` is implemented once in `hop/launch.py`; adapters don't launch.
- F ← adapters: for *structured* limit detection F reads `Session.limit_events` produced by adapters, and uses `hop/limits.py` text patterns only as fallback.
- G wraps public functions only (`build_pack`, `get_adapter`, `Adapter.list_sessions/load`, `build_argv`); never reaches into module internals.
- H consumes the public CLI/library API and must not import private helpers.

## Testing rules

- Real-format fixtures only (`tests/fixtures/<agent>/home/...`); **no real secrets, no real user content**, ever. Secret-looking test strings are assembled at runtime in tests (see `tests/test_redact.py`) or are well-known documentation examples (`AKIAIOSFODNN7EXAMPLE`).
- Adapters: assert on the shared scenario (goal text, 2 pytest runs, edit of `todo/parser.py`, limit event) so the four adapters stay comparable.
- Unknown/malformed records must not raise - add a test with a truncated last line.
- Never touch the real `$HOME`: tests inject `root=` or monkeypatch `HOME`.
- Tests that need a real agent CLI are marked `@pytest.mark.e2e` and skipped unless `HOP_E2E=1` (see `docs/dev-env.md`).

## Style

`ruff` (config in `pyproject.toml`), line length 100, type hints on public functions, docstring on every module stating its owner. Keep modules small; prefer pure functions that take paths so they're testable.
