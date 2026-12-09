#!/usr/bin/env bash
# Build a SYNTHETIC repo + a FAKE `codex` CLI for the Hop demo. Owner: module I.
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# Touches only $DEMO_ROOT (default /tmp/hop-demo). Never reads real agent sessions or secrets.
set -euo pipefail
DEMO_ROOT="${DEMO_ROOT:-/tmp/hop-demo}"
rm -rf "$DEMO_ROOT"
mkdir -p "$DEMO_ROOT/home" "$DEMO_ROOT/fixtures" "$DEMO_ROOT/bin" "$DEMO_ROOT/acme-todo/todo" "$DEMO_ROOT/acme-todo/tests"

# --- fake target agent: prints what it would read, never calls any model/network ------------
cat > "$DEMO_ROOT/bin/codex" <<'FAKE'
#!/usr/bin/env bash
# DEMO STUB standing in for the Codex CLI. No network, no model.
prompt="${1:-}"
pack="$(printf '%s' "$prompt" | grep -o '/[^ ]*pack-[^ ]*\.md' | head -n1)"
printf '\033[1m[fake codex]\033[0m started in %s\n' "$PWD"
if [ -f "$pack" ]; then
  printf '[fake codex] reading %s\n' "$(basename "$pack")"
  grep -m1 '^- branch:' "$pack" | sed 's/^/[fake codex] /'
  grep -m1 '^- working tree:' "$pack" | sed 's/^/[fake codex] /'
  printf '\033[1m[fake codex]\033[0m next steps in the pack:\n'
  awk '/^## Next steps/{f=1;next} /^## /{f=0} f && NF' "$pack" | sed 's/^/[fake codex]   /'
  grep -m1 '^> You.ve hit' "$pack" | sed 's/^> //; s/ · resets.*//; s/^/[fake codex] why the handoff happened: /'
  printf '[fake codex] -> continuing from there, no re-explaining needed\n'
fi
FAKE
chmod +x "$DEMO_ROOT/bin/codex"

# --- fake source agent for the `hop watch` scene: prints a usage-limit message, then waits -----
cat > "$DEMO_ROOT/bin/claude" <<'FAKE'
#!/usr/bin/env bash
# DEMO STUB standing in for Claude Code. No network, no model.
printf '\033[1m[fake claude]\033[0m working on the due-date fix...\n'
sleep 1
printf "You've hit your session limit · resets 5:20pm (Asia/Shanghai)\n"
sleep 60
FAKE
chmod +x "$DEMO_ROOT/bin/claude"

# --- synthetic project -----------------------------------------------------------------------
cd "$DEMO_ROOT/acme-todo"
git init -q -b fix/due-date-tz
git config user.email demo@example.com && git config user.name "Hop Demo"
cat > todo/parser.py <<'PY'
from datetime import datetime


def parse_due_date(text: str) -> datetime:
    return datetime.fromisoformat(text)
PY
cat > tests/test_parser.py <<'PY'
from datetime import timezone

from todo.parser import parse_due_date


def test_parse_due_date_offset_is_utc():
    assert parse_due_date("2026-12-08T09:00:00+08:00").tzinfo == timezone.utc
PY
git add -A && git commit -q -m "add due-date parser" && git commit -q --allow-empty -m "add parser tests"
# uncommitted work "left behind" by the agent that ran out of quota
cat > todo/parser.py <<'PY'
from datetime import datetime, timezone

AWS_ACCESS_KEY_ID = "AKIAIOSFODNN7EXAMPLE"  # well-known AWS docs example key


def parse_due_date(text: str) -> datetime:
    dt = datetime.fromisoformat(text)
    return dt  # TODO: normalise to UTC
PY
echo "scratch notes" > NOTES.txt
# --- synthetic agent session logs: copies of the test fixtures (invented content) -------------
for a in claude codex gemini opencode; do cp -R "$REPO/tests/fixtures/$a/home" "$DEMO_ROOT/fixtures/$a"; done
echo "demo repo ready: $DEMO_ROOT/acme-todo"
