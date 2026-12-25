#!/bin/sh
# served.sh OUT N: the silent leg on a served hub, without and with the turn wait, N times each; the rules alone beside them.
out=$1; export PYTHONPATH="$PWD" SP2_NO_JOBDESK='cloud session: no jobdesk'; mkdir -p "$out"
printf '%s\n' nowait wait | xargs -P2 -I{} sh -c 'timeout "${RR_LIMIT:-280}" uv run --frozen python rr/stale_served.py {} '"$2"' "$0" > "$0/served-{}.txt" 2>&1' "$out"
uv run --frozen python rr/silent_rules.py > "$out/silent_rules.txt" 2>&1
grep -v '^{"what"' "$out"/served-*.txt | cut -c1-600; cat "$out/silent_rules.txt"
