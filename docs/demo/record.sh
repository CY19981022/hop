#!/usr/bin/env bash
# Re-record docs/demo/hop-demo.{cast,gif}. Owner: module I.
# Needs: asciinema (pip install asciinema), agg (https://github.com/asciinema/agg/releases) and
# bubblewrap (`bwrap`), plus the project venv on PATH so that `hop` resolves. Offline: no network,
# no accounts.
#
# The synthetic sessions in tests/fixtures say they were started in /home/dev/acme-todo, so the demo
# runs inside a bubblewrap sandbox that mounts /tmp/hop-demo as /home/dev (a private tmpfs is put over
# /home; the real /home/box stays reachable for the Python interpreter). Nothing real is read.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
cd "$HERE"
bash setup_demo.sh
SBX=(bwrap --dev-bind / / --tmpfs /home --bind /home/box /home/box --bind /tmp/hop-demo /home/dev
     --chdir /home/dev/acme-todo)
ASCIINEMA_CONFIG_HOME=/tmp/hop-demo-asciinema "${SBX[@]}" asciinema rec --overwrite --cols 132 --rows 30 --command "bash $PWD/demo.sh" "$HERE/hop-demo.cast"
agg --font-size 15 --speed 1.0 --last-frame-duration 3 "$HERE/hop-demo.cast" "$HERE/hop-demo.gif"
ls -l hop-demo.gif
