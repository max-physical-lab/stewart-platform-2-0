#!/bin/sh
# many.sh JOBS "CASE CASE ..." "CASE ..." : one hub per quoted group, JOBS at a time; results in $OUT/N.jsonl, what each printed in $OUT/N.txt
export SP2_NO_JOBDESK='cloud session: no jobdesk'
jobs=$1; shift
: "${OUT:?}"; mkdir -p "$OUT"
list=$(mktemp); n=0
for g in "$@"; do n=$((n + 1)); echo "$n $g" >> "$list"; done
xargs -P "$jobs" -L1 sh -c 'k=$0; uv run python lab/life.py "$OUT/$k.jsonl" "$@" > "$OUT/$k.txt" 2>&1; echo "group $k rc $?"' < "$list"
cat "$OUT"/*.jsonl | wc -l
