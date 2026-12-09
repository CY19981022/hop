# Hop benchmark results - agent `opencode`

- hop 0.1.0.dev0 · repeats per cell: 2 · tasks: 5 · per-run timeout: 500s · updated 2026-12-08T20:44:44+00:00
- **Small sample, single model, few repeats per cell: differences are indicative, not statistically established.** See bench/README.md.

## All tasks

| condition | completed | rate | 95% CI | mean time (s) | mean steps | mean tool calls | mean tokens (total) | mean tokens (in+out) | timeouts |
|---|---|---|---|---|---|---|---|---|---|
| none | 4/10 | 40% | 17-69% | 132.0 | 15.3 | 18.8 | 526651 | 37230 | 0 |
| summary | 10/10 | 100% | 72-100% | 117.8 | 8.9 | 10.9 | 124240 | 17923 | 0 |
| log-tail | 4/10 | 40% | 17-69% | 231.2 | 24 | 32.7 | 803129 | 68473 | 0 |
| hop | 6/10 | 60% | 31-83% | 148.8 | 13.5 | 19.1 | 298738 | 31456 | 0 |

## Hard / noisy: key requirement mid-session, buried under long tool output

| condition | completed | rate | 95% CI | mean time (s) | mean steps | mean tool calls | mean tokens (total) | mean tokens (in+out) | timeouts |
|---|---|---|---|---|---|---|---|---|---|
| none | 0/4 | 0% | 0-49% | 163.4 | 23.8 | 26.5 | 1003434 | 59082 | 0 |
| summary | 4/4 | 100% | 51-100% | 89.0 | 6.2 | 8.2 | 62040 | 10968 | 0 |
| log-tail | 0/4 | 0% | 0-49% | 222.2 | 27 | 31.5 | 1159956 | 89364 | 0 |
| hop | 0/4 | 0% | 0-49% | 138.4 | 13.5 | 18.5 | 247540 | 27878 | 0 |

## Hard / big diff: 1000+ line mostly-mechanical diff, small key change

| condition | completed | rate | 95% CI | mean time (s) | mean steps | mean tool calls | mean tokens (total) | mean tokens (in+out) | timeouts |
|---|---|---|---|---|---|---|---|---|---|
| none | 0/2 | 0% | 0-66% | 148.5 | 15.5 | 24.5 | 492129 | 44769 | 0 |
| summary | 2/2 | 100% | 34-100% | 144.3 | 14 | 18.5 | 295704 | 34776 | 0 |
| log-tail | 0/2 | 0% | 0-66% | 317.3 | 18 | 29.5 | 256094 | 35166 | 0 |
| hop | 2/2 | 100% | 34-100% | 132.9 | 15.5 | 20.5 | 577308 | 50140 | 0 |

## Hard / hidden state: clue only in git stash, untracked files or a reverted attempt

| condition | completed | rate | 95% CI | mean time (s) | mean steps | mean tool calls | mean tokens (total) | mean tokens (in+out) | timeouts |
|---|---|---|---|---|---|---|---|---|---|
| none | 4/4 | 100% | 51-100% | 92.2 | 6.8 | 8.2 | 67130 | 11610 | 0 |
| summary | 4/4 | 100% | 51-100% | 133.4 | 9 | 9.8 | 100707 | 16451 | 0 |
| log-tail | 4/4 | 100% | 51-100% | 197.3 | 24 | 35.5 | 719820 | 64236 | 0 |
| hop | 4/4 | 100% | 51-100% | 167.1 | 12.5 | 19 | 210651 | 25691 | 0 |

## Per task (accepted runs / valid runs)

| task | category | none | summary | log-tail | hop |
|---|---|---|---|---|---|
| t15-noisy-log-parser | hard-noisy | 0/2 | 2/2 | 0/2 | 0/2 |
| t16-noisy-finance-export | hard-noisy | 0/2 | 2/2 | 0/2 | 0/2 |
| t17-bigdiff-carrier-migration | hard-bigdiff | 0/2 | 2/2 | 0/2 | 2/2 |
| t18-hidden-stash-reserve | hard-hidden-state | 2/2 | 2/2 | 2/2 | 2/2 |
| t19-hidden-reverted-cache | hard-hidden-state | 2/2 | 2/2 | 2/2 | 2/2 |
