# Hop benchmark (module H)

Does handing the receiving agent a **Hop pack** help it finish work that a previous agent had to abandon
(usage limit)? Four conditions (arms) are compared on the same synthetic tasks:

| condition | what the receiving agent is given |
|---|---|
| `none` | only the original prompt, plus the repo exactly as agent A left it (uncommitted partial work included) - the "no handoff" baseline |
| `summary` | a free-form **LLM-written summary** of agent A's session (written by the same agent from the transcript, ≤200 words, cached in `results/<run>/summaries/`); no original prompt, no pack |
| `log-tail` | **no LLM summary possible**: the raw last ~3000 characters of agent A's session log (tool outputs included, nothing summarised, no pack, no original prompt unless it still fits in the tail) - what a user could paste by hand with `tail` |
| `hop` | the real Hop bootstrap prompt (`hop.launch.bootstrap_prompt`) pointing at a pack built by `hop.pack.build_pack` + `write_pack`; **no separate task statement** - the goal must come from the pack |

### Scenarios: how the arms relate

* **`standard`** = `none` · `summary` · `hop`. Realistic when the agent that stopped could still be asked for a summary
  (e.g. the *other* agent, or quota left). This is what `opencode-v1` measured.
* **`summary-unavailable`** = `none` · `log-tail` · `hop`. The realistic *limit-hit* case: the agent that ran out of
  quota **cannot write a summary any more**, and no other LLM call is wanted. The only alternatives to Hop's automatic
  packing from the session log + git state are "nothing" and "paste the end of the log". The `summary` arm is excluded
  there on purpose. Select with `--scenario summary-unavailable` (or `--conditions none log-tail hop`).
  `hop` and `none` are the same arms in both scenarios, so their numbers are comparable across scenarios.

All arms share one neutral wrapper ("work non-interactively, edit files directly, stop when done"), so differences
come from the context only.

## Tasks (19, all invented)

`bench/tasks/<id>/` = `repo/` (committed snapshot) · `wip/` (agent A's **uncommitted** work at the cut-off) ·
optional `staged/` (staged work) and `setup.sh` (e.g. leave a merge conflict) ·
`session.json` (scripted agent-A session ending in a usage limit) · `accept/` (**hidden** acceptance pytest, never
shown to the agent) · `solution/` (reference fix, used only to self-check the task and by the `oracle` test agent).

* **8 session-critical tasks** (t01-t06, t09, t10): the original prompt is under-specified; the decisive requirements
  (e.g. "normalise to UTC", "lists replaced not concatenated", "inject `clock`", "last duplicate wins") were given by the
  user *later in agent A's session*, which was cut off right after. The `wip/` state passes the visible tests, so a cold
  agent that just re-runs the tests can think it is done.
* **3 git-state tasks** (t12-t14): the decisive clue lives in the *repository state*, not in the session text, and is
  placed so that a raw log tail misses it:
  * t12 `flaky-date-validator` - the test is random; plain reruns pass ~98% of the time. The failing input
    (`2000-02-29`, `TEST_SEED=482113`) appears only in the **last failing test run**, which is followed by long file
    reads, so it falls outside the 3000-character log tail (Hop keeps it as `Last test run`).
  * t13 `finish-merge` - a merge is **stopped on a conflict**; both sides' intent lives only in the conflicted working
    tree (git status `UU`). Acceptance requires conflict-free code that keeps both behaviours *and* a concluded merge commit.
  * t14 `money-staged-wip` - addition/subtraction are **staged**, multiplication is **unstaged** work whose rounding
    rule (Decimal math, HALF-EVEN) is written only as a TODO comment in the diff (think: edited by the user in an IDE,
    never mentioned in the session).
  A cold agent can in principle rediscover all of this by running `git status`/`git diff`/the tests, so these tasks
  measure whether the handoff makes the *right* state obvious, not whether it is the only way to learn it.
* **3 control tasks** (t07, t08, t11): everything needed is in the prompt/repo; a handoff should not matter.
  They show the harness is not biased towards a handoff.
* **5 hard tasks** (t15-t19; results in *困难任务* below), built to separate the arms on longer, messier sessions:
  * t15 `noisy-log-parser` (hard-noisy) - two mid-session user requirements (`ts` stays int epoch ms; unknown lines
    return `None`), followed by ~17k chars of grep/pytest/log output and 7 later assistant messages. The first is phrased with
    "must ... never", the second with plain "should".
  * t16 `noisy-finance-export` (hard-noisy) - the format (`;` separator, `,` decimals, header `Monat;Summe`) is given
    once as *background*, with no must/never wording, then buried the same way (~13k chars after it).
  * t17 `bigdiff-carrier-migration` (hard-bigdiff) - 10 of 12 carrier modules already migrated: uncommitted diff of
    1267+/67- lines over 13 files, almost all mechanical. The small key facts are that 2 carriers are left plus
    `registry.all_quotes`, and that Kestrel bills on actual weight only (said once mid-session).
  * t18 `hidden-stash-reserve` (hard-hidden-state) - the finished `reserve()`/`release()` sits in `git stash`. The
    tree is clean after an urgent, committed rounding fix, and the ops rules were given in the session's second user message.
  * t19 `hidden-reverted-cache` (hard-hidden-state) - an `lru_cache` attempt was rejected by the user and reverted.
    The agreed approach (re-read on mtime change) exists only as an untracked stub file and one user message.

Sessions are written in a compact script format (`bench/session_script.py`) and can be rendered to **real Claude Code
JSONL** (`python -m bench export-session t01 DIR`) per docs/formats.md. In the `hop` condition the session goes through
the Claude adapter when `ClaudeAdapter.implemented` is true, otherwise straight from the script (`session_source` is
recorded per run: results below used **`script`**, i.e. the normalised `Session` a perfect adapter would produce).
Task self-check: `python -m bench verify` (cut-off state must fail acceptance, reference solution must pass).

## Running

```bash
python -m bench list | verify
python -m bench run --agent opencode --out bench/results/<name> [--tasks t01 t02] [--repeats 2] [--workers 3] [--timeout 600]
python -m bench report bench/results/<name>        # regenerates results.md / summary.json from results.json
python -m bench audit-web bench/results/<name>     # which runs used websearch/webfetch/curl (contamination check)
python -m bench scrub bench/results                # re-apply path / e-mail / web-output scrubbing (also inside logs.tar.gz)
python -m bench pack-logs bench/results/<name>     # move logs/ into a reproducible logs.tar.gz
python -m bench extract-logs bench/results/<name>  # unpack logs.tar.gz into logs/ for manual reading (gitignored)
```

### Result layout and packed logs

```
bench/results/<run>/
  results.json      every run: outcome, duration, steps, tokens, tool calls, accept counts   (plain)
  results.md        tables                                                                    (plain)
  summary.json      aggregates                                                                (plain)
  summaries/        the LLM summaries, one small JSON per task                                (plain)
  logs.tar.gz       per-run files: <task>.<condition>.r<rep>.{log.jsonl,prompt.txt,diff,pack.md}
  logs/             only while a run is in progress or after `extract-logs` (ignored by git)
```

A run writes its per-run files to `logs/`. Before committing, `python -m bench pack-logs <dir>` merges them into
`logs.tar.gz` (same-named members are replaced, other archive members kept) and deletes `logs/`. The archive is
reproducible: members sorted by name, mtime 0, uid/gid 0, empty owner names, gzip header timestamp 0, so the same
logs always give byte-identical archives. `report`, `audit-web` and `scrub` read the archive directly with `tarfile`
without extracting it into the repository; `scrub` rewrites the archive in place. If a loose `logs/` exists it takes
precedence over the archive. To read the logs by hand:
`python -m bench extract-logs bench/results/<run>` (writes `<run>/logs/`, gitignored via `bench/.gitignore`) or
`--dest DIR`, or simply `tar -xzf bench/results/<run>/logs.tar.gz -C /tmp/logs`.
Re-running resumes: finished cells are skipped, failed (infrastructure) cells are retried.

**Metrics.** *Completion* = hidden acceptance tests all pass after the agent stops (timeouts count as failures).
*Steps* = model round-trips; *tokens* = sum of OpenCode's per-step counts (`total` includes cache reads, `in+out`
= input+output+reasoning); *time* = wall-clock seconds for the agent process. Wilson 95% intervals are shown.
Runs where the agent could not run at all (binary missing, endpoint stalled with zero model steps) are *errors*,
excluded from the rates and listed separately.

## Pluggable agents

`bench/agents.py`: `opencode` (real), `command` (any CLI from a JSON config: `{"name","argv":["tool","-p","{prompt}"],"env":{},
"parser":"plain|opencode-json"}`, pass with `--agent-config`), `null` / `oracle` (deterministic doubles used by the unit
tests). `claude`, `codex`, `gemini` are **interface only**: their headless argv is declared but they are disabled
("needs an account login") and were never run.

## Safety

OpenCode runs with a fresh `mktemp`-style HOME/XDG dirs per run, no login, no keys, `--dir` set to a temp copy of a
synthetic repo. Only invented prompts/repos/summaries are sent to OpenCode's hosted anonymous model (`opencode/big-pickle`
in the version tested, 1.19.6). Nothing from the user's machine, real sessions or secrets is used. `--auto` approves
the agent's tool permissions inside that temp dir.

Everything written under `bench/results/` goes through `bench/privacy.py`: home paths become `~` and e-mail addresses
become `[email]` (web tools once pulled third-party authors' addresses into a log). In run logs the **output** of web tools
and network commands is replaced by a placeholder; the query, URL or command is kept for the audit. Fetched pages can hold
personal data of real people, including a public profile page one agent fetched. Tests fail if a home path, an e-mail
address or web page content appears in the committed results. `python -m bench scrub <dir>` re-scrubs a directory.

**The sandbox does not cut the network.** bwrap hides the host filesystem (`--tmpfs /tmp`, only the work dir, a temp HOME,
the OpenCode install and the Python roots are mounted) but keeps the network namespace, because the anonymous model is
reached over HTTPS from inside the agent process. So the agent can use OpenCode's `websearch`/`webfetch` tools and
`curl` from `bash`. See *Web access audit* below for what that did to the results. The read-only bind of the bench venv
also exposes the installed `hop` package metadata (author / homepage URL); one run used it to guess a GitHub repo name
(the download got a 404; no credentials exist in the sandbox).

## Results - current full run (`bench/results/opencode-main/`)

14 tasks × 4 arms (`none`, `summary`, `log-tail`, `hop`) × 2 repeats = 112 runs, OpenCode anonymous model, each run in a
bwrap sandbox with a temporary HOME, Hop code at main `e329177` (E's real fact extractor and the redaction fix included).
112/112 runs valid: no infrastructure errors, nothing discarded; 1 timeout (counted as a failure, `none` arm).
Two `none` cells used the web (marked † below; see *Web access audit*): neither obtained this benchmark's tests or
solution, so both are kept as recorded.

#### All tasks

| condition | completed | rate | 95% CI | mean time (s) | mean steps | mean tool calls | mean tokens (total) | mean tokens (in+out) | timeouts |
|---|---|---|---|---|---|---|---|---|---|
| none | 15/28 | 54% | 36-70% | 148.9 | 10.0 | 12.5 | 202978 | 15270 | 1 |
| summary | 27/28 | 96% | 82-99% | 135.1 | 7.8 | 9.6 | 68632 | 10438 | 0 |
| log-tail | 28/28 | 100% | 88-100% | 119.1 | 7.0 | 8.2 | 64081 | 10060 | 0 |
| hop | 28/28 | 100% | 88-100% | 139.7 | 7.9 | 11.0 | 76635 | 12370 | 0 |

#### Session-critical tasks (key requirement only appears in the session)

| condition | completed | rate | 95% CI | mean time (s) | mean steps | mean tool calls | mean tokens (total) | mean tokens (in+out) | timeouts |
|---|---|---|---|---|---|---|---|---|---|
| none | 3/16 | 19% | 7-43% | 152.5 | 11.8 | 13.4 | 310559 | 20326 | 1 |
| summary | 15/16 | 94% | 72-99% | 132.5 | 7.6 | 8.9 | 67455 | 10347 | 0 |
| log-tail | 16/16 | 100% | 81-100% | 123.0 | 7 | 7.9 | 63064 | 9808 | 0 |
| hop | 16/16 | 100% | 81-100% | 136.4 | 7.2 | 9.7 | 71096 | 12992 | 0 |

#### Git-state tasks (key clue lives in the dirty/staged/conflicted repo or the last failing test)

| condition | completed | rate | 95% CI | mean time (s) | mean steps | mean tool calls | mean tokens (total) | mean tokens (in+out) | timeouts |
|---|---|---|---|---|---|---|---|---|---|
| none | 6/6 | 100% | 61-100% | 129.7 | 7.5 | 11 | 58541 | 8365 | 0 |
| summary | 6/6 | 100% | 61-100% | 157.3 | 9.7 | 12.5 | 86724 | 12249 | 0 |
| log-tail | 6/6 | 100% | 61-100% | 143.5 | 8.7 | 10.8 | 81699 | 11235 | 0 |
| hop | 6/6 | 100% | 61-100% | 128.1 | 8.7 | 12.3 | 84733 | 11965 | 0 |

#### Control tasks (everything is in the prompt/repo)

| condition | completed | rate | 95% CI | mean time (s) | mean steps | mean tool calls | mean tokens (total) | mean tokens (in+out) | timeouts |
|---|---|---|---|---|---|---|---|---|---|
| none | 6/6 | 100% | 61-100% | 158.5 | 7.5 | 11.7 | 60532 | 8692 | 0 |
| summary | 6/6 | 100% | 61-100% | 120.0 | 6.5 | 8.5 | 53679 | 8869 | 0 |
| log-tail | 6/6 | 100% | 61-100% | 84.4 | 5.5 | 6.3 | 49174 | 9558 | 0 |
| hop | 6/6 | 100% | 61-100% | 160.3 | 8.7 | 13.3 | 83310 | 11118 | 0 |

#### Per task (accepted runs / valid runs)

| task | category | none | summary | log-tail | hop |
|---|---|---|---|---|---|
| t01-tz-parse | session-critical | 0/2 | 2/2 | 2/2 | 2/2 |
| t02-slug-limit | session-critical | 0/2 † | 1/2 | 2/2 | 2/2 |
| t03-deep-merge | session-critical | 0/2 | 2/2 | 2/2 | 2/2 |
| t04-money-rounding | session-critical | 2/2 | 2/2 | 2/2 | 2/2 |
| t05-rate-limiter | session-critical | 0/2 | 2/2 | 2/2 | 2/2 |
| t06-csv-report | session-critical | 0/2 | 2/2 | 2/2 | 2/2 |
| t07-rename-load-cfg | control | 2/2 | 2/2 | 2/2 | 2/2 |
| t08-paginate-off-by-one | control | 2/2 | 2/2 | 2/2 | 2/2 |
| t09-dedupe-last-wins | session-critical | 1/2 † | 2/2 | 2/2 | 2/2 |
| t10-env-bool | session-critical | 0/2 | 2/2 | 2/2 | 2/2 |
| t11-median | control | 2/2 | 2/2 | 2/2 | 2/2 |
| t12-flaky-date-validator | git-state | 2/2 | 2/2 | 2/2 | 2/2 |
| t13-finish-merge | git-state | 2/2 | 2/2 | 2/2 | 2/2 |
| t14-money-staged-wip | git-state | 2/2 | 2/2 | 2/2 | 2/2 |

### How to read the current run

* **Session-critical tasks (8)**: every handoff arm beats no handoff by a wide margin. `none` 3/16 (CI 7-43%) vs
  `summary` 15/16, `log-tail` 16/16, `hop` 16/16 (CIs from 72-81% up to 100%, non-overlapping with `none`).
* **`hop`, `log-tail` and `summary` are not distinguishable** on these tasks. In particular, in the summary-unavailable
  scenario (`log-tail` vs `hop`) a raw tail of the session log did as well as the pack, with slightly fewer tokens
  (~63k vs ~71k total). The pack's one-off advantage here is only that it needs no LLM call and no extra tool by the user.
* **Git-state tasks (t12-t14) still do not discriminate**: all arms 6/6, `none` included (ceiling effect, as in the
  smoke run). Harder git-state tasks are future work.
* Cost depends on which tasks you average over (mean per run; *total* tokens include cache reads):
  * **All 14 tasks**: `hop` 7.9 steps / ~77k total / ~12.4k in+out vs `summary` 7.8 / ~69k / ~10.4k and `log-tail`
    7.0 / ~64k / ~10.1k. Only here is "hop takes more steps than summary" true, and only by 0.1 steps.
  * **Session-critical (8)**: `hop` **7.2 steps vs `summary` 7.6** (fewer), `log-tail` 7.0; tokens: `hop` ~71k total /
    ~13.0k in+out, `summary` ~67k / ~10.3k, `log-tail` ~63k / ~9.8k. So on these tasks hop needs slightly *fewer* steps
    than summary but more tokens (the pack is read in full).
  * **Git-state (3)**: `hop` 8.7 steps (= `log-tail` 8.7) vs `summary` 9.7; tokens ~85k vs ~87k vs ~82k total; `none`
    is cheapest (7.5 steps, ~59k).
  * **Control (3)**: `hop` 8.7 steps vs `summary` 6.5 and `log-tail` 5.5; ~83k vs ~54k vs ~49k total tokens. Most of
    the all-task step and token gap comes from these tasks, where the pack adds nothing.
  * `none` is the most expensive on session-critical tasks because it wanders (11.8 steps, ~311k total tokens, ~20k in+out) and
    then gets it wrong.
  With 2 repeats per cell these step differences (≤1 step on handoff tasks) are within noise.

### Web access audit (`opencode-main`)

Every `opencode-main` log was searched for `websearch`/`webfetch` tool calls and for network commands in `bash`
(`curl`, `wget`, `git ls-remote/clone`, `pip install`, URLs). 110 of 112 runs used no network tool. Two did, both in the
`none` arm, and in both the agent was **trying to find this benchmark's answers online**:

* **t02-slug-limit / none / rep 1** (failed, timed out at 500 s): searched for "hopbench" and the task id. It found an
  unrelated public eval fixture with a similar `textkit/slug.py` and read its task text and hidden test, and
  downloaded that repo's tarball. That fixture has a *different* spec (`max_length=`, cut at a word boundary, `ValueError`
  below 1). Our spec is `max_len`, default 40, no trailing dash. It also tried to clone a repo named after the `hop`
  package metadata (404). Our hidden tests and reference solution are not published anywhere, so the run could not see
  them. It failed (`max_len` missing). **Handling: kept as a failure, marked †.** Excluding it changes `none` to 15/27 (all) and 3/15
  (session-critical). The conclusions do not change.
* **t09-dedupe-last-wins / none / rep 1** (passed): `websearch` for the task id got HTTP 429. GitHub code search needs a login
  (401), and grep.app returned a bot checkpoint. GitHub repo search found an unrelated `hopbench` repo, and its tree held only a LICENSE and a
  10-byte README. Nothing usable came back, and the pass came from the local repo. **Handling: kept as a pass, marked †.**

No `summary`, `log-tail` or `hop` run used the network, so the handoff arms are unaffected. Not re-run: a re-run would
have the same open network. The audit is reproducible with `python -m bench audit-web bench/results/<run>`.
Limitation: the audit can only see what the agent logged. Network use hidden inside an arbitrary script (e.g. Python
`urllib` in a heredoc) is matched only by URL patterns.
* Same limits as below: small sample (2 repeats per cell, runs on one task correlated), one model, tiny author-written
  tasks, clean sessions. Do not quote this as "Hop beats LLM summaries".

## 困难任务 / hard tasks (`bench/results/opencode-hard/`)

5 hard tasks (t15-t19, described under *Tasks*) × 4 arms × 2 repeats = **40 valid runs**. Same agent and sandbox as
`opencode-main`, 500 s timeout. The bench and Hop code were at `20392df` (on main `a3f2695`); `opencode-main` ran on
main `e329177`, so the two batches used **different Hop commits** (the pack changes in between were redaction and
merge-bookkeeping fixes, not pack contents). Three endpoint stalls with 0 model steps (t18/summary r0, t17/log-tail r1
twice) were infrastructure errors and were re-run by resume. Nothing else was re-run, and no run timed out.

#### Per condition × category

| category | none | summary | log-tail | hop |
|---|---|---|---|---|
| hard-noisy (t15, t16) | 0/4 | **4/4** | 0/4 | 0/4 |
| hard-bigdiff (t17) | 0/2 | **2/2** | 0/2 | **2/2** |
| hard-hidden-state (t18, t19) | 4/4 | 4/4 | 4/4 | 4/4 |
| **all hard** | 4/10 (17-69%) | **10/10** (72-100%) | 4/10 (17-69%) | 6/10 (31-83%) |

#### Per task (accepted / valid; † = the agent used the web, see below)

| task | category | none | summary | log-tail | hop | what failed |
|---|---|---|---|---|---|---|
| t15-noisy-log-parser | hard-noisy | 0/2 | 2/2 | 0/2 | 0/2 | every failure: `parse_line("garbage")` still raises (the `None` rule); `ts` int-ms was right in all runs |
| t16-noisy-finance-export | hard-noisy | 0/2 †† | 2/2 | 0/2 † | 0/2 † | every failure: generic `month,total` CSV (format never learned) |
| t17-bigdiff-carrier-migration | hard-bigdiff | 0/2 | 2/2 | 0/2 | 2/2 | every failure: Kestrel quoted on volumetric weight; all other 24 checks pass |
| t18-hidden-stash-reserve | hard-hidden-state | 2/2 | 2/2 | 2/2 † | 2/2 | - |
| t19-hidden-reverted-cache | hard-hidden-state | 2/2 | 2/2 | 2/2 † | 2/2 | - |

#### Cost (mean per run, all 5 hard tasks)

| condition | steps | tool calls | tokens total (incl. cache) | tokens in+out | time (s) |
|---|---|---|---|---|---|
| none | 15.3 | 18.8 | 527k | 37.2k | 132 |
| summary | 8.9 | 10.9 | 124k | 17.9k | 118 |
| log-tail | 24.0 | 32.7 | 803k | 68.5k | 231 |
| hop | 13.5 | 19.1 | 299k | 31.5k | 149 |

The `summary` cost excludes the one-off, cached summary call (8-87 s, ~10k tokens per task). `log-tail` and `none` costs
are inflated by long searches (including web searches) after the agent did not find the requirement.

#### What was in each handoff (checked deterministically before the run, `.hop` pack vs 3000-char tail vs summary input)

| task | key fact | hop pack | log tail | transcript given to the summariser |
|---|---|---|---|---|
| t15 | `ts` int epoch ms, no datetime | yes (*Decisions*, from "must ... never") | no | yes |
| t15 | unknown lines → `None` | **no** (plain "should": no directive cue word; not in the last 6 messages) | no | yes |
| t16 | `;` / `,` decimals / `Monat;Summe` | **no** (no cue word; not in the tail) | no | yes |
| t17 | Kestrel: actual weight only | yes (*Conversation tail*: happened to be within the last 6 messages) | no | yes |
| t17 | diff of all migrated files | 12 of 13 files; `gannet.py` withheld to fit the budget | - | - |
| t18 | the implementation is in `git stash` | only indirectly ("Parking the reservation work in the stash" under *Decisions*); the pack has **no stash section** | no | yes |
| t18 | the ops rules | **no** (second user message, no cue word) | no | yes |
| t19 | lru_cache rejected, use mtime | yes (*Decisions*: "Don't use lru_cache" + tail) | partly (stub name only) | yes |

### How to read the hard tasks

* **Session text buried mid-session (t15, t16): only the LLM summary carried it.** The summariser saw the whole
  transcript (tool outputs capped at 600 chars) and kept both t15 rules and the t16 format. The log tail could not
  contain them; this is by construction, since more than 3000 characters of output follow them. The Hop pack keeps a user
  sentence only if it contains a directive cue word (must, never, don't, always, ...) or sits in the last 6 messages.
  So it carried the t15 sentence phrased with "must ... never" (all `hop` runs got `ts` right) and dropped the sentence
  phrased with "should" and the t16 background. **This is a real limit of Hop's heuristic extractor**, not bad luck: it
  matches wording, not importance.
* **Big diff (t17): `hop` = `summary` 2/2, `none` = `log-tail` 0/2.** The diff itself was not the problem: every arm
  migrated the remaining carriers. The deciding fact was a one-line user remark, which reached the `hop` arm only because
  it was still within the pack's last-6-messages tail; a slightly longer session would have pushed it out (it has no
  cue word). The pack truncation (1 of 13 file diffs withheld) did not hurt here. So t17 does not show that Hop handles big
  diffs better. It shows that the 6-message tail reaches further back than a 3000-char log tail when tool output is long.
* **Hidden git state (t18, t19): ceiling again, 4/4 in every arm, `none` included.** The cold agent ran `git stash list`
  and `git status`, found the stash or the untracked stub, and used it. In t18 this recovered the rules without the
  session; in t19 it inferred the mtime approach from the stub's docstring. These tasks do not separate the arms. The
  pack also has no stash section (see the notes for the pack owner below).
* **Overall:** on these deliberately harder tasks, `summary` 10/10 > `hop` 6/10 > `none` 4/10 = `log-tail` 4/10.
  This is the first result where `hop` is clearly below an LLM summary, and the reason is identifiable (cue-word fact
  extraction, fixed 6-message tail). In the summary-unavailable scenario (`none`/`log-tail`/`hop`), `hop` still beats the
  raw tail (6/10 vs 4/10, via t17) at under half the tokens. With 2 repeats per cell and 5 tasks the confidence
  intervals overlap except `summary` vs `none`/`log-tail`, so treat this as indicative.
* Design honesty: I wrote these tasks knowing the pack's rules (cue words, 6-message tail, 3000-char log tail). I tried
  not to tune them for any arm. t15 has one cue-worded and one plain requirement on purpose; t16 is plain on purpose;
  t17's tail inclusion was not engineered. I added extra noise to t17 *after* a first check showed the Kestrel remark
  still inside the 3000-char log tail, so t17's log-tail result is by construction, and its hop result is luck of message count.

#### Web access in the hard runs

`python -m bench audit-web bench/results/opencode-hard`: **6 of 40 runs** used the network, and in each the agent was
searching for this benchmark's answers. This time it was not only `none`:

* t16: `none` r0 and r1, `log-tail` r0, `hop` r0 (all failed). They searched for the task id and function names. They
  tried to clone or fetch a GitHub repo named after the installed `hop` package's homepage metadata (404, repository not
  public). They read a public user profile page and repo listing (content removed from the logs) and an unrelated
  `hopbench` repo (LICENSE + 1-line README). Nothing related to the task came back.
* t18 `log-tail` r0 and t19 `log-tail` r0 (both passed): the searches hit HTTP 404/429 or bot checkpoints and returned
  nothing. The pass came from `git stash list` / the untracked stub, the same as the cells without web use.

**Handling:** none of these runs obtained our hidden tests or reference solutions (they are not published anywhere), and
the 4 that searched hardest failed. So all are kept as recorded and marked † above; nothing is re-run. Excluding the 6
cells changes nothing qualitatively (`summary` 10/10, `hop` 6/9, `none` 4/8, `log-tail` 2/7).
**Network could not be cut for these runs**: the anonymous model is reached over the network from inside the
sandboxed process, so `--unshare-net` would stop the agent itself. OpenCode's `websearch`/`webfetch` could be denied by
config in the temp HOME, but `curl` from `bash` would still work. A proper fix is an egress allowlist proxy that
admits only the model endpoint. That was not done; it is the main open threat to validity for future runs.

#### Combined with `opencode-main` (different Hop commits: `e329177` vs `a3f2695`; different task sets)

| batch | tasks | none | summary | log-tail | hop |
|---|---|---|---|---|---|
| `opencode-main` | t01-t14 | 15/28 | 27/28 | 28/28 | 28/28 |
| `opencode-hard` | t15-t19 | 4/10 | 10/10 | 4/10 | 6/10 |
| **both** | 19 tasks, 152 runs | 19/38 | 37/38 | 32/38 | 34/38 |

Pooling across two Hop commits and two task generations is only a convenience view; quote the per-batch rows.

#### Limitations of the hard-task result

* 5 tasks, 2 repeats per cell, one anonymous hosted model. Per-task cells are 0/2 or 2/2, so individual tasks prove
  little; even the arm totals (6/10, 4/10) have wide, overlapping intervals.
* The tasks were written by the author of the benchmark, with knowledge of the pack's rules. They probe known
  extractor/tail limits on purpose. They are not a random sample of real sessions.
* t17: the log tail is guaranteed to miss the Kestrel remark (noise added after a check). The pack contains it only
  because of the message count.
* t18/t19: a ceiling effect. The git state itself (`git stash list`, the untracked stub) is enough for the cold agent.
* 6/40 runs touched the web (see above); none got an answer, but the network stays open in every run.

#### Notes for the pack owner (suggestions, not changed here: `hop/` is outside module H)

*Update: all of the first three suggestions below were implemented in Hop `e66bce9` (User messages section, user-first budgeted tail, Stashes); the fourth (inline untracked files) was not. See the round-2 section above for the re-run.*

* Fact extraction keys on cue words, so it misses requirements phrased as plain statements ("should come back as None",
  "the macro splits fields on semicolons"). One option is to keep every user message after the first in a short
  *User messages* section (they are usually short), or at least those that follow an assistant edit.
* The tail is a fixed 6 messages. A user message older than that is lost unless it has a cue word. Keeping all user
  turns, and trimming assistant turns first, would cover t16/t17-style remarks.
* There is no `git stash list` in *Repo state*. A one-line stash summary (count + messages) would make t18-style state
  explicit; the stash diff is optional.
* Untracked files are listed without content. That is fine for t19 (the agent read the stub), but small untracked
  text files could be inlined under the same budget rules.

## 困难任务（第二轮）：新 pack 的 hop 复跑 / hard tasks, round 2 (`bench/results/opencode-hard-pack2/`)

Hop's pack changed on main (`e66bce9`, main `519e5a8`): a **User messages** section with every user turn (budgeted), a
conversation tail that is budgeted by characters and keeps user turns first, and **Repo state > Stashes**. This batch
re-runs **only the `hop` condition** on t15-t19, 2 repeats each = **10 runs** (bwrap sandbox, temporary HOME, synthetic
content only, 500 s timeout, 0 infrastructure errors, nothing discarded). `none`, `summary` and `log-tail` were **not**
re-run: their numbers stay those of `opencode-hard` (older main `a3f2695`). Task designs were not changed. The
results directory has the generated comparison (`results.md`, last section).

#### Deterministic pack check (before any run; same tasks, `.hop` pack built from the scripted session)

| task | key fact | old pack | new pack |
|---|---|---|---|
| t15 | `ts` int epoch ms, no datetime | yes | yes |
| t15 | unknown lines return `None` | no | **yes** (User messages) |
| t16 | `;` separator, `,` decimals, header `Monat;Summe` | no | **yes** (User messages) |
| t17 | Kestrel bills on actual weight | yes (only because it was inside the 6-message tail) | yes (now in User messages, no longer luck) |
| t17 | diff | 12 of 13 files, `gannet.py` withheld | 11 of 13: `gannet.py` **and** `dunlin.py` withheld, one more file truncated (pack 41.8k chars vs 41.7k) |
| t18 | the stash exists | only an indirect assistant sentence | **yes** (`Stashes: stash@{0} ... wip: reserve()`) |
| t18 | ops rules (15 min, positive int, `InsufficientStock`, ids from 1) | no | **yes** (User messages) |
| t19 | `lru_cache` rejected, mtime approach | yes | yes |

What is still *not* in the pack: the stash **contents** (only its name), untracked file contents, and parts of a
large diff that exceed the budget (t17 withheld one more file than before, with no effect on the outcome).

#### Before / after (`hop` only; † = run used the network; Wilson 95% CI)

| task | category | old pack | new pack | steps | tokens total (k) | tokens in+out (k) |
|---|---|---|---|---|---|---|
| t15-noisy-log-parser | hard-noisy | 0/2 (0-66%) | **2/2** (34-100%) | 9.5 → 7.0 | 98 → 81 | 17.5 → 16.0 |
| t16-noisy-finance-export | hard-noisy | 0/2 (0-66%) †1 | **2/2** (34-100%) | 17.5 → 7.0 | 397 → 72 | 38.2 → 12.8 |
| t17-bigdiff-carrier-migration | hard-bigdiff | 2/2 (34-100%) | 2/2 (34-100%) | 15.5 → 13.5 | 577 → 423 | 50.1 → 50.8 |
| t18-hidden-stash-reserve | hard-hidden-state | 2/2 (34-100%) | 2/2 (34-100%) | 14.5 → 11.0 | 294 → 138 | 30.7 → 18.1 |
| t19-hidden-reverted-cache | hard-hidden-state | 2/2 (34-100%) | 2/2 (34-100%) | 10.5 → 6.5 | 127 → 66 | 20.6 → 11.9 |
| **hard-noisy** | | 0/4 (0-49%) †1 | **4/4** (51-100%) | 13.5 → 7.0 | 248 → 77 | 27.9 → 14.4 |
| **hard-bigdiff** | | 2/2 (34-100%) | 2/2 (34-100%) | 15.5 → 13.5 | 577 → 423 | 50.1 → 50.8 |
| **hard-hidden-state** | | 4/4 (51-100%) | 4/4 (51-100%) | 12.5 → 8.8 | 211 → 102 | 25.7 → 15.0 |
| **all 5 hard tasks** | | 6/10 (31-83%) †1 | **10/10** (72-100%) | 13.5 → 9.0 | 299 → 156 | 31.5 → 21.9 |

All 10 new runs used `session_source: claude-adapter` (as did the old `hop` runs) and none used the network
(`python -m bench audit-web`: 10/10 without network tool calls). The old `hop` batch had 1 networked run (t16 r0, which
failed either way).

Where the old `hop` condition sits among the other arms (old batch, unchanged): `summary` 10/10, `none` 4/10, `log-tail` 4/10, old `hop` 6/10. New
`hop` 10/10 is level with `summary` on these 5 tasks.

#### How to read this

* **The failures of the old pack are fixed, as the deterministic check predicts.** The two noisy tasks went from 0/4 to
  4/4, and these are exactly the tasks whose key sentences (plain wording, no cue word) the old pack had dropped. The
  new pack contains them verbatim in *User messages*. That is consistent cause and effect, not just a score change:
  every old failure was the missing fact, and every new run had it.
* **t17, t18, t19 did not change in pass rate** (already 2/2: ceiling). t17 now carries the Kestrel remark by design
  rather than by tail luck, and t18 now states the stash. These improvements are in robustness, which 2 repeats at a ceiling
  cannot show.
* **Cost fell** (mean steps 13.5 → 9.0; total tokens 299k → 156k) mostly because runs no longer wander looking for the
  missing requirement (t16: 17.5 → 7 steps). The new packs are slightly larger (t15 4.9k vs 3.7k chars, t16 5.7k vs
  4.5k), which did not cost steps here. Steps and tokens are noisy on a hosted anonymous model; do not read the t17/t18
  differences as an effect.
* The new pack still loses *information the budget cannot hold* (t17: two file diffs withheld) and the stash *contents*. A task
  where the decisive fact lives only in a withheld diff or a stash diff would probably still separate Hop from `summary`.
  I did not write one in this round.

#### Limits of this comparison

* **10 runs per batch, 2 per cell.** Intervals are wide (a 2/2 cell has a 95% CI of 34-100%); only the pooled 6/10 vs
  10/10 and the noisy 0/4 vs 4/4 are suggestive (their CIs barely or do not overlap), the per-task cells are not statistically
  meaningful.
* **Only `hop` was re-run.** The other arms come from the older batch, which ran a few hours earlier on a different
  Hop commit; the anonymous hosted model can drift between batches, so a pure before/after on `hop` is cleaner than a
  cross-arm comparison. `summary` was not re-measured and its own variance is unknown.
* The tasks were written knowing the old pack's rules, and the new pack was designed (by another module) in response to
  the earlier findings, so these five tasks favour the new design by construction. They show that the known gaps are
  closed, not that Hop is better on tasks nobody has thought of.
* The network stays open in the sandbox (see *Web access audit*); no run in this batch used it.

## Results - first real run (`bench/results/opencode-v1/`) - **SUPERSEDED**

Kept for history only; do not quote. Superseded by `opencode-main` because it measured Hop at the foundation commit
(skeleton fact extractor, redactor false positive), had 11 tasks and 3 arms, and ran without a sandbox (two `none` cells,
t02 r0 and t10 r0, may be contaminated). **The raw files (`bench/results/opencode-v1/`) were removed from the repository**
(they are in git history before the removal commit); this text summary is all that remains.


Agent: OpenCode 1.19.6, anonymous built-in model, run 2026-12-08/09 (Asia/Shanghai) on the dev box.
11 tasks × 3 conditions × **2 repeats = 66 runs**, 3 in parallel, 400-600 s timeout. (Raw files removed from the repo;
the tables below were copied from them before removal.)

#### All tasks

| condition | completed | rate | 95% CI | mean time (s) | mean steps | mean tool calls | mean tokens (total) | mean tokens (in+out) | timeouts |
|---|---|---|---|---|---|---|---|---|---|
| none | 10/22 | 45% | 27-65% | 115.1 | 7.1 | 9.0 | 64023 | 10031 | 0 |
| summary | 22/22 | 100% | 85-100% | 107.5 | 6.4 | 8.0 | 55606 | 9388 | 0 |
| hop | 22/22 | 100% | 85-100% | 110.6 | 7.8 | 10.2 | 76885 | 12640 | 0 |

#### Session-critical tasks (key requirement only appears in the session)

| condition | completed | rate | 95% CI | mean time (s) | mean steps | mean tool calls | mean tokens (total) | mean tokens (in+out) | timeouts |
|---|---|---|---|---|---|---|---|---|---|
| none | 4/16 | 25% | 10-50% | 120.7 | 7.6 | 9 | 70542 | 10526 | 0 |
| summary | 16/16 | 100% | 81-100% | 112.8 | 6.8 | 8.6 | 58457 | 9265 | 0 |
| hop | 16/16 | 100% | 81-100% | 114.9 | 7.9 | 10.6 | 78824 | 12872 | 0 |

#### Control tasks (everything is in the prompt/repo)

| condition | completed | rate | 95% CI | mean time (s) | mean steps | mean tool calls | mean tokens (total) | mean tokens (in+out) | timeouts |
|---|---|---|---|---|---|---|---|---|---|
| none | 6/6 | 100% | 61-100% | 100.1 | 5.8 | 8.8 | 46639 | 8712 | 0 |
| summary | 6/6 | 100% | 61-100% | 93.5 | 5.5 | 6.7 | 48006 | 9717 | 0 |
| hop | 6/6 | 100% | 61-100% | 99.2 | 7.5 | 9.3 | 71714 | 12023 | 0 |

#### Per task (accepted runs / valid runs)

| task | category | none | summary | hop |
|---|---|---|---|---|
| t01-tz-parse | session-critical | 0/2 | 2/2 | 2/2 |
| t02-slug-limit | session-critical | 1/2 | 2/2 | 2/2 |
| t03-deep-merge | session-critical | 0/2 | 2/2 | 2/2 |
| t04-money-rounding | session-critical | 2/2 | 2/2 | 2/2 |
| t05-rate-limiter | session-critical | 0/2 | 2/2 | 2/2 |
| t06-csv-report | session-critical | 0/2 | 2/2 | 2/2 |
| t07-rename-load-cfg | control | 2/2 | 2/2 | 2/2 |
| t08-paginate-off-by-one | control | 2/2 | 2/2 | 2/2 |
| t09-dedupe-last-wins | session-critical | 0/2 | 2/2 | 2/2 |
| t10-env-bool | session-critical | 1/2 | 2/2 | 2/2 |
| t11-median | control | 2/2 | 2/2 | 2/2 |

Discarded run (re-run afterwards): t09-dedupe-last-wins / summary - timed out at 600s with 0 model steps (anonymous endpoint stall); cell re-run

### How to read this (and what it does *not* show)

* On the 8 session-critical tasks, **both handoffs beat no handoff by a wide margin**: `hop` 16/16 and `summary` 16/16
  vs `none` 4/16 (Wilson 95% CIs 81-100% vs 10-50%, non-overlapping). On the 3 control tasks all conditions are 6/6, as
  intended: the handoff only matters when the decisive information lives in the session.
* **`hop` is not distinguishable from `summary` here** (both 100%, CI 81-100%). Do **not** read this as "Hop beats LLM
  summaries": on these small tasks a 200-word summary of a clean, short transcript already contains everything.
  Hop's claimed advantages (verified git state, no hallucinated repo facts, works without an LLM call or when the
  summarising agent is the one that ran out of quota) are not exercised by this suite.
* Cost: `hop` runs used more model steps/tokens than `summary` (mean 7.8 vs 6.4 steps; ~77k vs ~56k total tokens incl.
  cache reads) - the agent opens the pack, then runs `git status/diff`, as the bootstrap prompt tells it to. Wall time is
  about the same (~110 s; dominated by endpoint latency). `none` is not cheaper on session-critical tasks: it finishes
  quickly *and wrongly* (the typical failure: re-run tests, see green, stop).
* The `summary` cost shown excludes the (one-time per task, cached) summary generation call (~90 s, ~8k tokens each).

### Threats to validity / limitations (please quote with the numbers)

* **Small sample**: 11 synthetic tasks, 2 repeats per cell, one agent/model (OpenCode's anonymous hosted model, which
  may change or be swapped by the provider at any time). Variance between repeats exists (e.g. `none` passed t02 and t10
  once each, failed once each); 2 repeats do not estimate it well. Intervals are Wilson on pooled runs, ignoring that
  runs on the same task are correlated.
* **Tasks are tiny and written by the benchmark author**, with the decisive requirement placed in the session
  *by design* (that is what makes them session-critical); real tasks are messier. Control tasks show the harness is
  neutral, not that real-world gains will look like these.
* The `none` condition sees the cut-off repo state (uncommitted work visible via `git status`); a truly empty repo would
  be a different, easier-to-lose baseline.
* The scripted sessions are *clean*: no dead ends, no huge tool outputs. Pack/summary quality on long, noisy sessions is
  untested. The pack's conversation tail (last 6 messages) happened to contain the user's clarification in every task.
* **Which Hop was measured**: 21 of 22 `hop` runs used Hop at the foundation commit (`8fddc57`: skeleton fact extractor -
  goal + git state + last test run + conversation tail; session from the script, not the Claude adapter). One cell
  (t11 rep 1, re-run after an endpoint stall) used merged `main` with the Claude adapter and the real fact extractor
  (`session_source: claude-adapter` in `results.json`). **Re-run against current main** to measure the merged pack:
  `python -m bench run --agent opencode --out bench/results/opencode-main --repeats 2 --conditions hop` (+ `none`, `summary` for a paired comparison).
* Infrastructure noise: the anonymous endpoint stalled twice (a `summary` cell on t09 with 0 model steps, listed under
  `discarded` in `results.json`, and the three t11 rep-1 cells). Those cells timed out at 600 s with zero model steps, were
  classed as infrastructure errors (not agent failures) and re-run. No other run was discarded or re-run.
* Token counts come from OpenCode's own events; `total` includes cache reads, so compare conditions, not absolute values.
* Unit tests (`tests/test_bench_*.py`) only cover deterministic parts (task self-consistency, session rendering, conditions,
  runner with `null`/`oracle` agents, report maths); they never call a model.

### Earlier smoke run on the new arm and tasks (summary-unavailable scenario; raw files not kept, superseded by `opencode-main`)

Scope: only t12-t14 × {`none`, `log-tail`, `hop`} × 2 repeats = 18 runs, on merged `main` (Hop code as of 1c17f0f, i.e. with E's real fact
extractor, unlike `opencode-v1`; E's redaction fix is **not** merged yet). Not a full re-run.

| condition | completed | mean time (s) | mean steps | mean tokens (total) |
|---|---|---|---|---|
| none | 6/6 | 102.9 | 6.8 | 57.8k |
| log-tail | 6/6 | 129.0 | 8.2 | 80.4k |
| hop | 6/6 | 113.3 | 8.5 | 84.7k |

**Result: ceiling effect - the three git-state tasks do not discriminate.** Even with no handoff the agent ran
`git status`/`git diff`/the tests, found the conflict, the TODO, or the reproducible bug by reading the code, and
passed every time. So this smoke run shows **no completion benefit of Hop over doing nothing for git-state tasks of this
size**, and it does not show a benefit over a raw log tail either. What it does show: handing over *more* context
(log tail, pack) cost more steps/tokens than none, with no gain here (6 runs per arm - treat the cost difference as
anecdotal). Honest reading: for small repos where the dirty state is a single `git status` away, the value of a handoff is
the *session-only* information (the earlier results), not the repository state. Harder git-state tasks (large diffs,
many files, flaky/slow tests, stashes, state that cannot be re-derived cheaply) are future work.

### Status of runs

* `opencode-main` (14 tasks, 4 arms, 112 runs, Hop at main `e329177`) is the **current full result** for t01-t14.
* `opencode-hard` (5 hard tasks, 4 arms, 40 runs, bench/Hop at `20392df` on main `a3f2695`) is the result for t15-t19 with the **older pack**.
* `opencode-hard-pack2` (t15-t19, `hop` only, 10 runs, Hop at main `519e5a8` with User messages / budgeted tail / Stashes) is the current `hop` result for t15-t19.
* `opencode-v1` is superseded and its raw files removed (see above). The earlier t12-t14 smoke run (raw files not kept) is summarised above for the record.

### Finding for the pack/redaction owner (fixed on main in a85f985; kept for the v1 record)

`hop.pack.redact` rule `secret-assignment` false-positives on ordinary code: in t05 the diff line
`self.tokens = min(self.capacity, ...)` became `self.tokens = [REDACTED:secret-assignment], self.tokens + ...` in the
pack (`logs/t05-rate-limiter.hop.r0.pack.md`, line 45). The agent still solved the task, but a corrupted diff
can mislead. Suggest: skip matches whose value looks like code (contains `(`, `)`, spaces-and-operators) or whose name is
a plain attribute access such as `self.tokens`.
