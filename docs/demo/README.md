# Demo (module I)

`hop-demo.gif` (≈300 KB, ~42 s) is embedded in the READMEs. It is recorded **offline** from a **synthetic** repo,
**copies of the synthetic session fixtures** in `tests/fixtures/` and **stub** `claude` and `codex` scripts - no real agent, no
real session (`~/.claude`, `~/.codex`, `~/.gemini`, ...), no network, no secrets (the only "secret" is AWS's
documented example key `AKIAIOSFODNN7EXAMPLE`).

| file | role |
|---|---|
| `setup_demo.sh` | builds `/tmp/hop-demo/acme-todo` (git repo with an uncommitted fix), fake `claude` and `codex` scripts in `/tmp/hop-demo/bin`, and copies `tests/fixtures/<agent>/home` to `/tmp/hop-demo/fixtures/<agent>` |
| `demo.sh` | the scripted session (typed commands + real `hop` output) |
| `record.sh` | runs setup, records `hop-demo.cast` with asciinema (inside bubblewrap), renders `hop-demo.gif` with agg |
| `hop-demo.cast` | asciicast v2 recording (text, diff-friendly) |
| `hop-demo.gif` | the rendered GIF |

## What it shows (everything real except the stub target agent)

1. `git status --short` - uncommitted work left behind.
2. `hop list --agent claude` - the synthetic Claude Code session for this directory.
3. `hop pack --from claude --to codex` - writes `.md` **and** `.json`, reports redactions.
4. The pack's first section `## Next steps`, then `## Why the handoff happened` and the `[REDACTED:...]` marker.
5. `hop resume --from claude --to codex` - the stub codex starts, reads the pack and repeats the next steps.
6. `hop watch --on-limit switch -- claude` (wrapper mode) - the stub claude prints a usage-limit message, `hop watch` packs and automatically relays to the stub codex.

## Sandbox (why bubblewrap)

The synthetic sessions in `tests/fixtures/` record their working directory as `/home/dev/acme-todo`, and the
adapters match sessions by that directory. To use them unchanged, `record.sh` runs the demo in a bubblewrap
(`bwrap`) sandbox that mounts `/tmp/hop-demo` as `/home/dev`. A private tmpfs covers `/home`, so no real home
directory is visible to the demo; `/home/box` is bound back only because the venv's Python interpreter lives there
(nothing in it is read by the demo). `HOME` is set to the copied fixture for Claude, never to a real home.

## What it does not show

`hop mcp`, `hop install-integrations`, and the log mode / `prompt` / `pack` variants of `hop watch`.

## Re-record

```bash
python -m venv .venv && .venv/bin/pip install -e . asciinema      # asciinema 2.x (pip)
# agg: download the binary from https://github.com/asciinema/agg/releases and put it on PATH
# bwrap: install bubblewrap (needs unprivileged user namespaces)
export PATH="$PWD/.venv/bin:$PATH"
script -qc "bash docs/demo/record.sh" /dev/null                    # asciinema needs a tty; `script` provides one
```

The recording touches only `/tmp/hop-demo` (override with `DEMO_ROOT`) and the files in this directory.
