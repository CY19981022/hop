# Hop benchmark results - agent `opencode`

- hop 0.1.0.dev0 · repeats per cell: 2 · tasks: 14 · per-run timeout: 500s · updated 2026-12-08T19:31:48+00:00
- **Small sample, single model, few repeats per cell: differences are indicative, not statistically established.** See bench/README.md.

## All tasks

| condition | completed | rate | 95% CI | mean time (s) | mean steps | mean tool calls | mean tokens (total) | mean tokens (in+out) | timeouts |
|---|---|---|---|---|---|---|---|---|---|
| none | 15/28 | 54% | 36-70% | 148.9 | 10.0 | 12.5 | 202978 | 15270 | 1 |
| summary | 27/28 | 96% | 82-99% | 135.1 | 7.8 | 9.6 | 68632 | 10438 | 0 |
| log-tail | 28/28 | 100% | 88-100% | 119.1 | 7.0 | 8.2 | 64081 | 10060 | 0 |
| hop | 28/28 | 100% | 88-100% | 139.7 | 7.9 | 11.0 | 76635 | 12370 | 0 |

## Session-critical tasks (key requirement only appears in the session)

| condition | completed | rate | 95% CI | mean time (s) | mean steps | mean tool calls | mean tokens (total) | mean tokens (in+out) | timeouts |
|---|---|---|---|---|---|---|---|---|---|
| none | 3/16 | 19% | 7-43% | 152.5 | 11.8 | 13.4 | 310559 | 20326 | 1 |
| summary | 15/16 | 94% | 72-99% | 132.5 | 7.6 | 8.9 | 67455 | 10347 | 0 |
| log-tail | 16/16 | 100% | 81-100% | 123.0 | 7 | 7.9 | 63064 | 9808 | 0 |
| hop | 16/16 | 100% | 81-100% | 136.4 | 7.2 | 9.7 | 71096 | 12992 | 0 |

## Git-state tasks (key clue lives in the dirty/staged/conflicted repo or the last failing test)

| condition | completed | rate | 95% CI | mean time (s) | mean steps | mean tool calls | mean tokens (total) | mean tokens (in+out) | timeouts |
|---|---|---|---|---|---|---|---|---|---|
| none | 6/6 | 100% | 61-100% | 129.7 | 7.5 | 11 | 58541 | 8365 | 0 |
| summary | 6/6 | 100% | 61-100% | 157.3 | 9.7 | 12.5 | 86724 | 12249 | 0 |
| log-tail | 6/6 | 100% | 61-100% | 143.5 | 8.7 | 10.8 | 81699 | 11235 | 0 |
| hop | 6/6 | 100% | 61-100% | 128.1 | 8.7 | 12.3 | 84733 | 11965 | 0 |

## Control tasks (everything is in the prompt/repo)

| condition | completed | rate | 95% CI | mean time (s) | mean steps | mean tool calls | mean tokens (total) | mean tokens (in+out) | timeouts |
|---|---|---|---|---|---|---|---|---|---|
| none | 6/6 | 100% | 61-100% | 158.5 | 7.5 | 11.7 | 60532 | 8692 | 0 |
| summary | 6/6 | 100% | 61-100% | 120.0 | 6.5 | 8.5 | 53679 | 8869 | 0 |
| log-tail | 6/6 | 100% | 61-100% | 84.4 | 5.5 | 6.3 | 49174 | 9558 | 0 |
| hop | 6/6 | 100% | 61-100% | 160.3 | 8.7 | 13.3 | 83310 | 11118 | 0 |

## Per task (accepted runs / valid runs)

| task | category | none | summary | log-tail | hop |
|---|---|---|---|---|---|
| t01-tz-parse | session-critical | 0/2 | 2/2 | 2/2 | 2/2 |
| t02-slug-limit | session-critical | 0/2 | 1/2 | 2/2 | 2/2 |
| t03-deep-merge | session-critical | 0/2 | 2/2 | 2/2 | 2/2 |
| t04-money-rounding | session-critical | 2/2 | 2/2 | 2/2 | 2/2 |
| t05-rate-limiter | session-critical | 0/2 | 2/2 | 2/2 | 2/2 |
| t06-csv-report | session-critical | 0/2 | 2/2 | 2/2 | 2/2 |
| t07-rename-load-cfg | control | 2/2 | 2/2 | 2/2 | 2/2 |
| t08-paginate-off-by-one | control | 2/2 | 2/2 | 2/2 | 2/2 |
| t09-dedupe-last-wins | session-critical | 1/2 | 2/2 | 2/2 | 2/2 |
| t10-env-bool | session-critical | 0/2 | 2/2 | 2/2 | 2/2 |
| t11-median | control | 2/2 | 2/2 | 2/2 | 2/2 |
| t12-flaky-date-validator | git-state | 2/2 | 2/2 | 2/2 | 2/2 |
| t13-finish-merge | git-state | 2/2 | 2/2 | 2/2 | 2/2 |
| t14-money-staged-wip | git-state | 2/2 | 2/2 | 2/2 | 2/2 |
