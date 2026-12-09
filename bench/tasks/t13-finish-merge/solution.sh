set -e
G="git -c user.name=Bench -c user.email=bench@example.invalid"
$G add -A
$G commit -q -m "Merge feature/member-discount"
