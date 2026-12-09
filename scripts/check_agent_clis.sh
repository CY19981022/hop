#!/usr/bin/env bash
# Print version + headless behaviour (no credentials) of each installed agent CLI, using a throw-away HOME.
set -uo pipefail
DIR="${HOP_CLI_DIR:-/workspace/hop-agent-clis}"
FH="$(mktemp -d /var/tmp/hop-fakehome.XXXXXX)"
export HOME="$FH" XDG_DATA_HOME="$FH/.local/share" CI=1
run() { local name=$1; shift; echo "== $name: $*"; timeout 60 "$@" </dev/null 2>&1 | head -5; echo "   exit=${PIPESTATUS[0]}"; }
for a in claude codex gemini opencode; do
  bin="$DIR/$a/node_modules/.bin/$a"
  [ -x "$bin" ] || { echo "== $a: NOT INSTALLED"; continue; }
  run "$a --version" "$bin" --version
done
run "claude headless" "$DIR/claude/node_modules/.bin/claude" -p "say hi"
run "codex headless" "$DIR/codex/node_modules/.bin/codex" exec "say hi"
run "gemini headless" "$DIR/gemini/node_modules/.bin/gemini" -p "say hi"
run "opencode headless" "$DIR/opencode/node_modules/.bin/opencode" run "say hi"
echo "fake HOME left at $FH (inspect sessions there, then rm -rf it)"
