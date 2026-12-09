#!/usr/bin/env bash
# Install the four agent CLIs into an isolated prefix (no -g, no sudo, no login). Idempotent.
set -euo pipefail
DIR="${HOP_CLI_DIR:-/workspace/hop-agent-clis}"
declare -A PKG=( [claude]=@anthropic-ai/claude-code [codex]=@openai/codex [gemini]=@google/gemini-cli [opencode]=opencode-ai )
for agent in claude codex gemini opencode; do
  mkdir -p "$DIR/$agent"
  if [ -x "$DIR/$agent/node_modules/.bin/$agent" ]; then echo "ok   $agent already installed"; continue; fi
  echo "npm  installing ${PKG[$agent]} -> $DIR/$agent"
  (cd "$DIR/$agent" && npm install --prefix . "${PKG[$agent]}" --no-audit --no-fund >/dev/null)
done
echo
echo "export PATH=\"$(printf '%s:' "$DIR"/*/node_modules/.bin)\$PATH\""
