#!/bin/sh
# table.sh [n]: the table before and after #1936, on four cores, into $OUT/table.jsonl: the host of the commit before it on both daemons, the host after it on the
# new daemon with the filter as it is and two calmer ones
set -eu
D=$(cd "$(dirname "$0")" && pwd); R=$(cd "$D/../.." && pwd); n=${1:-20}; base=8dedca522
sh "$D/run.sh" felt 30/500 rtbridge 1  # builds both daemons
[ -d "$R/../before" ] || git -C "$R" worktree add -q --detach "$R/../before" $base
cp -R "$R/web/assets/." "$R/../before/web/assets/" 2>/dev/null || { mkdir -p "$R/../before/web/assets"; cp -R "$R/web/assets/." "$R/../before/web/assets/"; }  # (the built files the host reads: git does not hold them)
cd "$R/../before"
uv run --project "$R" python "$D/jobs.py" table before 30/500 rtold,rtbridge "$n" > "$OUT/before.json"
PYTHONPATH=. uv run --project "$R" python "$D/calmsim.py" "$OUT/before.json" -j 4 -o "$OUT/before.jsonl"
cd "$R"
uv run python "$D/jobs.py" table after 30/500,60/150,120/30 rtbridge "$n" > "$OUT/after.json"
PYTHONPATH=. uv run python "$D/calmsim.py" "$OUT/after.json" -j 4 -o "$OUT/after.jsonl"
cat "$OUT/before.jsonl" "$OUT/after.jsonl" > "$OUT/table.jsonl"
uv run python "$D/tab.py" "$OUT/table.jsonl" kind,host,eng,f > "$OUT/table.txt"
cat "$OUT/table.txt"
