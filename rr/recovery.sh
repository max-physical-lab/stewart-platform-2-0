#!/bin/sh
export PYTHONPATH="$PWD" SP2_NO_JOBDESK='cloud session: no jobdesk'
printf '%s\n' "stale_rules" "stale_rules --break" "stale_board" "stale_board --break" "served" | xargs -P4 -I{} sh -c 'n=$(echo "{}" | tr -d " -"); case "{}" in served) uv run --frozen python rr/stale_served.py "$OUT/served" > "$OUT/$n.txt" 2>&1;; *) set -- {}; f=rr/$1.py; shift; uv run --frozen python $f "$@" > "$OUT/$n.txt" 2>&1;; esac; echo "rc $?" >> "$OUT/$n.txt"'
exit 0
