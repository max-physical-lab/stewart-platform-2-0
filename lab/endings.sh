#!/bin/sh
# endings.sh N HUBS "STALL ..." : HUBS hubs at once, N trials each, for each stall (ms)
export SP2_NO_JOBDESK='cloud session: no jobdesk'
for s in $3; do
  i=0; while [ $i -lt "$2" ]; do i=$((i+1)); uv run python lab/ending.py "$OUT/s$s-$i.jsonl" "$1" "$s" > "$OUT/s$s-$i.txt" 2>&1 & done; wait
  echo "stall $s:"; cat "$OUT"/s$s-*.jsonl | cut -c1-200
done
tail -5 "$OUT"/*.txt
