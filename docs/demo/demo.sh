#!/usr/bin/env bash
# The scripted terminal session that gets recorded. Owner: module I.
# Typing is simulated; every command's output is the REAL output of `hop` (only `codex` is a stub).
# Runs inside the bwrap sandbox from record.sh: cwd is /home/dev/acme-todo, HOME is a synthetic
# fixture home per agent (copied from tests/fixtures), never a real user home.
DEMO=/home/dev
export PATH="$DEMO/bin:$PATH" PS1='$ '
cd "$DEMO/acme-todo"
export HOME="$DEMO/fixtures/claude"
export PYTHONUNBUFFERED=1
G=$'\033[32m'; D=$'\033[2m'; R=$'\033[0m'; CLR=$'\033[H\033[2J\033[3J'
say()  { printf '%s# %s%s\n' "$D" "$1" "$R"; sleep 1.2; }
run()  { printf '%s$%s ' "$G" "$R"; for ((i=0;i<${#1};i++)); do printf '%s' "${1:i:1}"; sleep 0.03; done
         printf '\n'; sleep 0.4; eval "$1"; sleep "${2:-1.6}"; }
printf '%s' "$CLR"
say "Claude Code hit its usage limit mid-fix (synthetic repo + synthetic session fixtures, fake codex)"
run "git status --short" 1.2
say "Which sessions can Hop see for this directory?"
run "hop list --agent claude" 2.2
printf '%s' "$CLR"
say "Build a handoff pack from the Claude Code session (.md for the agent, .json for tools)"
run "hop pack --from claude --to codex" 2
say "It starts with the Next steps:"
run "sed -n '/^## Next steps/,/^## Goal/p' .hop/pack-*.md | head -n 4" 2.6
say "and records why the handoff happened, with secrets redacted:"
run "sed -n '/^## Why the handoff/,+1p' .hop/pack-*.md; grep -n 'REDACTED' .hop/pack-*.md | head -n 2" 3
printf '%s' "$CLR"
say "Hand off: start Codex in the same worktree, pointed at the pack"
run "hop resume --from claude --to codex 2>&1 | grep -v '^launch:'" 3.5
printf '%s' "$CLR"
say "Automatic relay: hop watch wraps the agent and switches when it hits a limit"
rm -f .hop/limits.json
run "hop watch --on-limit switch -- claude 2>&1 | grep -v '^hop: next:'" 4
