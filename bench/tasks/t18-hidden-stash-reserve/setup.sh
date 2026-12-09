set -e
G="git -c user.name=Bench -c user.email=bench@example.invalid"
cp -r "$HOPBENCH_TASK_DIR/stashed/." .
$G stash push -q -m "wip: reserve()"
cp -r "$HOPBENCH_TASK_DIR/fixcommit/." .
$G add -A
$G commit -q -m "fix: round half up in round_cents"
