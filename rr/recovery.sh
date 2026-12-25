#!/bin/sh
# recovery.sh: a suggestion gone stale, by the rules alone and on the C firmware, each with its broken control (--break: rc 1 is right).
export PYTHONPATH="$PWD" SP2_NO_JOBDESK='cloud session: no jobdesk'
printf '%s\n' "stale_rules" "stale_rules --break" "stale_board" "stale_board --break" | xargs -P4 -I{} sh -c 'n=$(echo "{}" | tr -d " -"); set -- {}; f=rr/$1.py; shift; uv run --frozen python $f "$@" > "$OUT/$n.txt" 2>&1; echo "rc $?" >> "$OUT/$n.txt"'
exit 0
