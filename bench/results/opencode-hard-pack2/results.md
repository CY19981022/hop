# Hop benchmark results - agent `opencode`

- hop 0.1.0.dev0 · repeats per cell: 2 · tasks: 5 · per-run timeout: 500s · updated 2026-12-08T21:56:47+00:00
- **Small sample, single model, few repeats per cell: differences are indicative, not statistically established.** See bench/README.md.

> **Only the `hop` condition was re-run here** (newer Hop pack). The other conditions are in `bench/results/opencode-hard` (older main); see the before/after section at the end.

## All tasks

| condition | completed | rate | 95% CI | mean time (s) | mean steps | mean tool calls | mean tokens (total) | mean tokens (in+out) | timeouts |
|---|---|---|---|---|---|---|---|---|---|
| hop | 10/10 | 100% | 72-100% | 165.7 | 9 | 13.4 | 155848 | 21921 | 0 |

## Hard / noisy: key requirement mid-session, buried under long tool output

| condition | completed | rate | 95% CI | mean time (s) | mean steps | mean tool calls | mean tokens (total) | mean tokens (in+out) | timeouts |
|---|---|---|---|---|---|---|---|---|---|
| hop | 4/4 | 100% | 51-100% | 141.3 | 7 | 10.2 | 76518 | 14406 | 0 |

## Hard / big diff: 1000+ line mostly-mechanical diff, small key change

| condition | completed | rate | 95% CI | mean time (s) | mean steps | mean tool calls | mean tokens (total) | mean tokens (in+out) | timeouts |
|---|---|---|---|---|---|---|---|---|---|
| hop | 2/2 | 100% | 34-100% | 226.5 | 13.5 | 21 | 422952 | 50792 | 0 |

## Hard / hidden state: clue only in git stash, untracked files or a reverted attempt

| condition | completed | rate | 95% CI | mean time (s) | mean steps | mean tool calls | mean tokens (total) | mean tokens (in+out) | timeouts |
|---|---|---|---|---|---|---|---|---|---|
| hop | 4/4 | 100% | 51-100% | 159.7 | 8.8 | 12.8 | 101625 | 15001 | 0 |

## Per task (accepted runs / valid runs)

| task | category | hop |
|---|---|---|
| t15-noisy-log-parser | hard-noisy | 2/2 |
| t16-noisy-finance-export | hard-noisy | 2/2 |
| t17-bigdiff-carrier-migration | hard-bigdiff | 2/2 |
| t18-hidden-stash-reserve | hard-hidden-state | 2/2 |
| t19-hidden-reverted-cache | hard-hidden-state | 2/2 |

## Before / after: `hop` with older vs newer Hop pack

Baseline: `bench/results/opencode-hard` (its `hop` runs; pack from the older Hop). This directory re-ran **only the `hop` condition**; `none`, `summary` and `log-tail` were not re-run, so the baseline rows are the only ones for those. Cells: accepted/valid (Wilson 95% CI); `†n` = n runs in that cell used the network.

Both batches use the same session source (`claude-adapter`), agent, sandbox and 500 s timeout. Old pack = Hop at a3f2695 (6-message tail, cue-word decisions, no stash info); new pack = Hop at 519e5a8 (User messages section, character-budgeted tail that keeps user turns first, Repo state > Stashes). Only 2 repeats per cell, 10 runs per batch; the two batches ran a few hours apart against an anonymous hosted model that can change, so some of the difference (especially in steps/tokens) may be endpoint or run-to-run variation. Task designs were not changed between the batches.

| task | category | before | after | steps b→a | tokens total k b→a | tokens in+out k b→a |
|---|---|---|---|---|---|---|
| t15-noisy-log-parser | hard-noisy | 0/2 (0-66%) | 2/2 (34-100%) | 9.5→7.0 | 98.2→80.7 | 17.5→16.0 |
| t16-noisy-finance-export | hard-noisy | 0/2 (0-66%) †1 | 2/2 (34-100%) | 17.5→7.0 | 396.9→72.4 | 38.2→12.8 |
| t17-bigdiff-carrier-migration | hard-bigdiff | 2/2 (34-100%) | 2/2 (34-100%) | 15.5→13.5 | 577.3→423.0 | 50.1→50.8 |
| t18-hidden-stash-reserve | hard-hidden-state | 2/2 (34-100%) | 2/2 (34-100%) | 14.5→11.0 | 294.3→137.6 | 30.7→18.1 |
| t19-hidden-reverted-cache | hard-hidden-state | 2/2 (34-100%) | 2/2 (34-100%) | 10.5→6.5 | 127.0→65.6 | 20.6→11.9 |
| **hard-bigdiff** | (category) | 2/2 (34-100%) | 2/2 (34-100%) | 15.5→13.5 | 577.3→423.0 | 50.1→50.8 |
| **hard-hidden-state** | (category) | 4/4 (51-100%) | 4/4 (51-100%) | 12.5→8.8 | 210.7→101.6 | 25.7→15.0 |
| **hard-noisy** | (category) | 0/4 (0-49%) †1 | 4/4 (51-100%) | 13.5→7.0 | 247.5→76.5 | 27.9→14.4 |
| **all** | (all) | 6/10 (31-83%) †1 | 10/10 (72-100%) | 13.5→9.0 | 298.7→155.8 | 31.5→21.9 |

### Deterministic pack check (key fact present in the pack?)

| task | fact | old pack | new pack |
|---|---|---|---|
| t15-noisy-log-parser | ts = int epoch ms, no datetime | yes | yes |
| t15-noisy-log-parser | unknown lines return None | no | yes |
| t16-noisy-finance-export | semicolon separator | no | yes |
| t16-noisy-finance-export | header Monat;Summe | no | yes |
| t16-noisy-finance-export | comma decimal | no | yes |
| t17-bigdiff-carrier-migration | Kestrel: actual weight only | yes | yes |
| t17-bigdiff-carrier-migration | registry MIGRATED TODO in diff | yes | yes |
| t18-hidden-stash-reserve | stash exists (Repo state > Stashes) | no | yes |
| t18-hidden-stash-reserve | ops rules (15 min, positive int, InsufficientStock, ids from 1) | no | yes |
| t19-hidden-reverted-cache | lru_cache rejected + mtime approach | yes | yes |
