# Hop

[English](README.md) · [简体中文](README.zh-CN.md)

**Claude hit its limit? `hop resume --to codex` and keep going - no re-explaining.**

Hop hands a coding-agent session from one agent CLI to another - **Claude Code, Codex CLI, Gemini CLI,
OpenCode** - using a *verified state pack*: what git says right now, what the last test run did, what was
already tried, what comes next. Secrets are redacted before anything is written. Everything runs locally.

![Hop demo: list the Claude Code session, pack it, resume in Codex](docs/demo/hop-demo.gif)

<sub>Demo: synthetic repo + the synthetic session fixtures from `tests/fixtures/` + a **stub** `codex`
(no real agent, no real sessions, no network). Re-record with
[`docs/demo/record.sh`](docs/demo/record.sh); details in [docs/demo/README.md](docs/demo/README.md).</sub>

> **Status: v0.1 (pre-alpha).** Works today: the four session adapters (Claude Code, Codex CLI, Gemini CLI,
> OpenCode), git collector, redactor, Markdown/JSON pack (`hop pack` repo-only **and** from a session),
> `hop resume` (incl. `--dry-run` and `--to auto`), `hop watch` (handoff on a usage limit; unattended chains
> are experimental), `hop list`,
> `hop doctor`, the MCP server (`hop mcp`) and `hop install-integrations`.
> The benchmark is done: results in [bench/README.md](bench/README.md).

## Why Hop

Most handoff tools ask an LLM to summarise the chat; that summary is only as reliable as the model's memory.
A Hop pack is built from **ground truth first, narrative second**:

| pack section | source | status |
|---|---|---|
| branch, HEAD, upstream ahead/behind, changed files, `git diff` vs HEAD, recent commits | read from **git** at pack time | works |
| secrets removed (`[REDACTED:<kind>]`) | regex redactor over every free-text field | works (best-effort) |
| *Next steps* (first section), goal, decisions, failed attempts, open questions | extracted heuristically from the previous agent's session log | works |
| last test run (command, exit code, counts, output tail) | from the session's tool calls; or re-run now with `--rerun-tests` | works |
| files the agent read / edited | from the agent's own tool-call log | works |
| why the handoff happened (usage-limit event) | structured limit record in the log | works |

Without a session (`hop pack --no-session`) you still get a useful cold-start pack built from git alone.

## Install

Requires Python ≥ 3.10 and `git`. Hop has **no runtime dependencies** (standard library only).

```bash
# Not on PyPI yet. Install the latest main straight from GitHub:
pipx install git+https://github.com/CY19981022/hop
# Upgrade later to the newest main:
pipx install --force git+https://github.com/CY19981022/hop

# Or install from a clone:
git clone https://github.com/CY19981022/hop && cd hop

pipx install .            # isolated, puts `hop` on PATH
uv tool install .         # same, with uv
pip install -e ".[dev]"   # development (see CONTRIBUTING.md)
```

Check it: `hop --version` and `hop doctor`.

## 30-second quick start

> **Review the handoff pack yourself before you launch the next agent.** Unattended chained
> handoffs are still experimental.

```bash
cd your-repo
hop doctor                                      # which agent CLIs / session stores exist on this machine
hop pack --no-session --to codex                # write .hop/pack-<time>.md + .json (repo state, redacted)
hop resume --no-session --to codex --dry-run    # show the exact command that would start codex
hop resume --no-session --to codex              # really start codex in this worktree, pointed at the pack
```

To include the previous agent's session (goal, next steps, tests, limit event):

```bash
hop list --agent claude                         # sessions of this directory, newest first (add --all for every directory)
hop resume --from claude --to codex             # read the newest Claude Code session, pack it, start codex
```

## Support matrix

| agent | session store read by the adapter | `pack` repo-only (`--no-session`) | `pack --from <agent>` (read its session) | `resume --to <agent>` (launch it) | `watch --agent <agent>` |
|---|---|:---:|:---:|:---:|:---:|
| Claude Code | `~/.claude/projects/<slug>/<id>.jsonl` (`CLAUDE_CONFIG_DIR`) | works | works | works (`claude "<prompt>"`) | works |
| Codex CLI | `~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl` (`CODEX_HOME`) | works | works | works (`codex "<prompt>"`) | works |
| Gemini CLI | `~/.gemini/tmp/<project>/chats/session-*` (`GEMINI_CLI_HOME`) | works | works | works (`gemini -i "<prompt>"`) | works |
| OpenCode | `~/.local/share/opencode/opencode.db` or legacy `storage/**.json` (`XDG_DATA_HOME`, `OPENCODE_DB`) | works | works | works (`opencode --prompt "<prompt>"`) | works |

"works" = implemented and covered by tests in this repo; launch flags were verified against `--help` of the
installed CLIs (see [docs/formats.md](docs/formats.md)) but **not** end-to-end against a logged-in agent.
Hop always starts a **new** session in the target agent that reads the pack; it never writes into any agent's
own session store.

## Commands at a glance

| command | what it does | status |
|---|---|---|
| `hop pack` | build a pack from repo state (+ a session); always writes `.md` **and** `.json` | works |
| `hop resume --to B\|auto` | pack (or reuse `--pack`), then start agent B in the same worktree; `auto` picks the next installed, non-limited agent | works (`--dry-run` to preview) |
| `hop watch [--agent A \| -- CMD]` | watch an agent (session log, or wrap the command) and relay to another agent when it hits a usage limit | works |
| `hop list [--all]` | list sessions per agent (default: this directory) | works |
| `hop doctor` | check python/git, agent CLIs on PATH, session stores | works |
| `hop mcp [serve\|tools\|config]` | MCP server over stdio so agents can pack/resume themselves | works |
| `hop install-integrations --agent X` | install Hop skill / slash-command files for an agent (dry-run unless `--apply`) | works |

Full reference with flags and exit codes: **[docs/usage.md](docs/usage.md)**.

## What a pack looks like

Abridged from [docs/examples/handoff-pack.example.md](docs/examples/handoff-pack.example.md), the sample
pack generated by `scripts/gen_pack_example.py` from the synthetic Claude Code fixture. Whole lines were
removed where a `…` line appears: the full diff, the test-run output and the conversation tail.
**`## Next steps` is the first section.**

````markdown
# Hop handoff pack  ·  claude → codex

- created: 2026-12-08T09:30:00+00:00  ·  hop 0.1.0.dev0  ·  schema 0.1
- working dir: `/home/dev/acme-todo`  ·  session: `3f2a9c1e-7b64-4d0a-9a51-0c1d2e3f4a5b`

> Start with **Next steps**. Verified state first, narrative second: *Repo state* was read from git at pack time; session facts were extracted heuristically from the previous agent's log. Re-check with `git status`.

## Next steps
1. (in progress) Normalise parsed datetimes to UTC in parse_due_date
2. Add a regression test for naive input
3. Run the full test suite
4. Make the failing tests pass: `pytest -x -q` (1 failed, 14 passed in 0.41s)
5. Review the uncommitted changes (`git diff HEAD`), then commit or continue.

## Goal
> The test test_parse_due_date in tests/test_parser.py fails when the date has a timezone offset like 2026-12-07T09:00:00+08:00. Fix the parser in todo/parser.py without breaking the other tests.

## Repo state (verified)
- branch: `fix/due-date-tz`  ·  HEAD: `feb6ea559229`
- working tree: DIRTY

### Changed files
- `modified` todo/parser.py
- `untracked` .env  _(sensitive file; content withheld)_
- `untracked` scratch.txt  _(path only; content not included)_

### Diff stat
```
todo/parser.py | 4 ++--
 1 file changed, 2 insertions(+), 2 deletions(-)
```

…

### Withheld from this pack
Content of these files is not included (sensitive file, or cut to fit the size budget):
- .env

### Recent commits
- `feb6ea55` parser: parse naive ISO timestamps

### Stashes
- `stash@{0}` 2026-12-07T09:14:20+08:00 - On fix/due-date-tz: experiment: strptime with %z
```
todo/parser.py | 2 +-
 1 file changed, 1 insertion(+), 1 deletion(-)
```

## Last test run
- command: `pytest -x -q`  ·  exit code: None  ·  source: session
- result: 1 failed, 14 passed in 0.41s
…

## Files touched in the session
- `edit` todo/parser.py

## User messages
**Turn 1**
> The test test_parse_due_date in tests/test_parser.py fails when the date has a timezone offset like 2026-12-07T09:00:00+08:00. Fix the parser in todo/parser.py without breaking the other tests.

**Turn 2**
> Also keep naive timestamps working, and leave tests/test_parser.py alone.

## Decisions
- I'll switch to datetime.fromisoformat and normalise to UTC.
- Decision: normalise with .astimezone(timezone.utc).

## Failed attempts (do not repeat)
- Bash: python -m mypy todo/ - todo/parser.py:5: error: Incompatible return value type
- Tried patching strptime with a custom format but that didn't work - %z cannot parse the +08:00 colon on Python 3.10.

## Why the handoff happened
> You've hit your session limit · resets 5:20pm (Asia/Shanghai)

## Conversation tail
…

---
redactions: 2 (aws-access-key×1, secret-assignment×1)
size: ~1524 tokens (estimate)
````

The JSON twin follows the published [JSON Schema](schemas/handoff-pack.schema.json)
(`schema_version: "0.1"`). Contract details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## How Hop differs from similar tools

(Facts below come from each project's public repository/docs as of 2026-12-08; check them for updates.)

| | Hop | [CC Switch](https://github.com/farion1231/cc-switch) | [Continuous-Claude-v3](https://github.com/parcadei/Continuous-Claude-v3) |
|---|---|---|---|
| What it is | CLI that moves *work state* between agent CLIs | Desktop app that switches API providers and manages MCP / Skills / Prompts for many agent tools | Claude Code workflow framework: hooks, skills and a continuity ledger / YAML handoffs |
| Main job | "agent A is out of quota, continue in agent B" | "point Claude Code / Codex / Gemini CLI … at a different provider or endpoint in one click" | "keep Claude Code's context across `/clear`, compaction and new sessions" |
| Crosses agents | Yes (Claude Code, Codex, Gemini CLI, OpenCode) | Manages several tools' configs side by side | Built around Claude Code |
| Where the state comes from | git at pack time + the previous agent's session log | n/a (config management) | handoff documents written by the agent via skills/hooks |
| Touches your provider keys / config | No | Yes - that is its purpose | No |

They solve adjacent problems and can be combined (e.g. use CC Switch to change providers, Hop to carry the
task to another agent). Hop does not replace either.

## Privacy and redaction

* Local only: Hop reads local files and runs `git`; it makes **no network calls** and has **no telemetry**.
* Redaction runs on every free-text field before a pack is written: cloud/API keys (AWS, GitHub, Anthropic,
  OpenAI, Google, Slack, Stripe, npm), JWTs, bearer tokens, private-key blocks, credentials in URLs,
  `NAME=value` assignments whose name looks secret (`*_TOKEN`, `*PASSWORD*`, ...), plus entropy detection of
  long random-looking tokens. Each hit leaves a `[REDACTED:<kind>]` marker and is counted in the pack footer.
* Sensitive files (`.env`, `*.pem`, SSH keys, ...) may be listed by path, but their content never enters the
  diff; it is replaced by `[content omitted: sensitive file]`.
* It is **best-effort, not a guarantee** - review a pack before sharing it. `--no-redact` exists and is unsafe.
* Packs go to `<repo>/.hop/`, which contains a `.gitignore` of `*`, so they are not committed by accident. They
  may still contain proprietary diffs: treat them like source code.
* Untracked files are listed but their *content* is not included in the diff.

Security reports: see [SECURITY.md](SECURITY.md).

## FAQ

**Does Hop call an LLM or the network?** No. The v0.1 design has no LLM calls and no network access.

**Does it continue the *same* session in the other agent?** No. Hop starts a *new* session in the target agent
and tells it to read the pack first; it never forges or edits another agent's session files.

**Do I need a session?** No: `--no-session` packs the repo state only. With `--from <agent>` the pack also
carries goal, next steps, decisions, failed attempts, test results and the limit event.

**Which agent is the target by default?** There is no default; `hop resume` requires `--to`.

**Where is the config file?** v0.1 has none. Behaviour is controlled by flags and the environment variables
listed in [docs/usage.md](docs/usage.md#environment-variables).

**Windows / macOS?** Pure standard-library Python; CI currently runs on Linux only (TODO: verify macOS/Windows).

**Is the pack safe to paste into a chat?** Only after you reviewed it - redaction can miss things.

## Benchmark

The benchmark ([bench/README.md](bench/README.md)) compares four conditions: no handoff (`none`), an
LLM-written summary of the previous session (`summary`), the raw tail of the session log (`log-tail`) and a
Hop pack (`hop`). There are two sets of tasks: 14 **standard tasks** (112 runs) and 5 **hard tasks** (40 runs
in round 1, plus 10 runs in which only `hop` was re-run with a newer pack in round 2). All runs used
OpenCode's anonymous hosted model.

**Standard tasks** (t01-t14):

- **Session-critical tasks** (8 tasks; the key requirement only appears in the session): every handoff condition
  beats no handoff by a wide margin - `none` 3/16 (19%, 95% CI 7-43%) vs `summary` 15/16 (94%),
  `log-tail` 16/16 and `hop` 16/16 (100%).
- **On the standard tasks, `hop`, `log-tail` and `summary` are not distinguishable.** In the *summary-unavailable*
  scenario, a raw tail of the session log did as well as the pack, with slightly fewer tokens (~63k vs ~71k
  total). The pack's advantage there is only that it needs no LLM call and no extra tool by the user.
- **Git-state tasks** (t12-t14): all conditions completed 6/6, `none` included - a ceiling effect; these tasks do
  not discriminate between conditions.

**Hard tasks, round 1** (t15-t19, older pack; [details](bench/README.md#困难任务--hard-tasks-benchresultsopencode-hard)):
built to separate the conditions on longer, messier sessions.

- **In round 1, `summary` was clearly better on the hard tasks**: `summary` 10/10, `hop` 6/10, `none` 4/10,
  `log-tail` 4/10.
- Requirements buried mid-session and phrased without cue words such as must/never (t15, t16) were carried over
  only by the LLM summary. The older Hop pack kept a user sentence only if it had such a cue word or sat in a
  fixed 6-message tail, so it dropped them. This was a real limitation of Hop's heuristic extraction, not bad
  luck.
- In the *summary-unavailable* scenario (`none`, `log-tail`, `hop`), `hop` did better than the log tail
  (6/10 vs 4/10; the difference comes from t17) and used under half the tokens. Each cell has only 2 runs and
  the confidence intervals overlap, so treat this comparison as indicative only.
- The hard hidden-state tasks (t18, t19) hit a ceiling again: 4/4 in every condition, `none` included.

**Hard tasks, round 2: `hop` re-run with the new pack**
([details](bench/README.md#困难任务第二轮新-pack-的-hop-复跑--hard-tasks-round-2-benchresultsopencode-hard-pack2)):
the pack gained a `## User messages` section with every user turn, a conversation tail budgeted by characters
that keeps user turns first, and a `### Stashes` subsection in *Repo state*. Only the `hop` condition was
re-run on the same 5 hard tasks (2 repeats each, 10 runs).

- `hop` went from 6/10 (95% CI 31-83%) to **10/10** (72-100%); on the noisy-session tasks (t15, t16) from
  0/4 (0-49%) to 4/4 (51-100%).
- Mean total tokens per run fell from 299k to 156k, and mean steps from 13.5 to 9.0. None of the 10 new runs
  used the network.
- `summary` 10/10, `none` 4/10 and `log-tail` 4/10 were **not re-run**; they are the round-1 numbers. With the
  new pack, `hop` is **level with** `summary` on these 5 tasks (10/10 vs 10/10).
- Limits of round 2:
  - Small sample (2 runs per cell), and the intervals are wide. For the pooled totals, the intervals of
    6/10 (31-83%) and 10/10 (72-100%) overlap. For the noisy-session tasks, the intervals of 0/4 (0-49%)
    and 4/4 (51-100%) do not overlap, but with only 2 runs per cell this is still indicative only.
  - Only `hop` was re-run. The other conditions come from round 1, which ran a few hours earlier, so
    cross-condition comparisons may be affected by drift of the hosted model.
  - The tasks were written around known limits of the older pack, and the new pack was designed in response to
    those findings, so these tasks favour the new design.
  - The pack still does not include the *contents* of stashes (only the stash name and a diff stat) or the
    contents of untracked files.

General limits: small sample (2 repeats per cell), one model, small tasks written by the benchmark author,
and open network access during the runs. Do not quote any of this as "Hop beats LLM summaries".

## Roadmap (v0.1)

- [x] contracts (`model.py`, JSON Schema), CLI skeleton, git collector, redactor, Markdown/JSON renderer
- [x] `hop pack` (repo-only), `hop resume` (+ `--dry-run`), `hop doctor`, launch argv for 4 agents
- [x] session adapters: Claude Code, Codex CLI, Gemini CLI, OpenCode
- [x] fact extraction from sessions (goal / decisions / failed attempts / next steps), last test run
- [x] `hop watch` (usage-limit detection → resume, wrapper and log modes; unattended chains experimental)
- [x] `hop mcp` server and agent skill / slash-command files (`skills/`, `hop install-integrations`)
- [x] benchmark: no handoff vs LLM summary vs raw log tail vs Hop pack ([bench/README.md](bench/README.md))
- [ ] publish to PyPI (name `hop-agent`)

## Contributing

~9 contributors work in parallel in separate git worktrees with disjoint file ownership - read
[CONTRIBUTING.md](CONTRIBUTING.md) and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Please follow the
[Code of Conduct](CODE_OF_CONDUCT.md). Release notes: [CHANGELOG.md](CHANGELOG.md).

## License

MIT © 2026 CY19981022 - see [LICENSE](LICENSE).
