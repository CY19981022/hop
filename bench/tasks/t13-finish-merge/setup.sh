set -e
G="git -c user.name=Bench -c user.email=bench@example.invalid"
$G checkout -q -b feature/member-discount
cp -r "$HOPBENCH_TASK_DIR/branches/feature/." .
$G add -A
$G commit -q -m "feature: member discount"
$G checkout -q main
cp -r "$HOPBENCH_TASK_DIR/branches/main/." .
$G add -A
$G commit -q -m "main: half-up rounding"
$G merge feature/member-discount >/dev/null 2>&1 || true
