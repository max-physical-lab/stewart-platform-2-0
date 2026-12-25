#!/bin/sh
# goals.sh SEEDS NAME: G1 and G2 on emulated hubs of this checkout, under the name NAME
set -eu
D=$(cd "$(dirname "$0")" && pwd); cd "$D/../.."
export SP2_NO_JOBDESK='cloud session: no jobdesk'
PYTHONPATH=. uv run python "$D/goals.py" "$1" "$OUT/goals.jsonl" "$2"
uv run python "$D/goalstab.py" "$OUT/goals.jsonl" > "$OUT/table.txt"; cat "$OUT/table.txt"
