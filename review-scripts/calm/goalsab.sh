#!/bin/sh
# goalsab.sh "SEED ..." BRANCH: goals.py on this checkout ("new") and on BRANCH ("main"), turn about on one machine, the one that goes first changing every time
set -eu
D=$(cd "$(dirname "$0")" && pwd); cd "$D/../.."; HERE=$PWD; THERE=$(mktemp -d)/there
export SP2_NO_JOBDESK='cloud session: no jobdesk'
git fetch -q origin "$2" && MAIN=$(git rev-parse FETCH_HEAD)
cp -a "$HERE" "$THERE" && git -C "$THERE" checkout -q -f --detach "$MAIN"
one() { (cd "$1" && git log --oneline -1 && PYTHONPATH=. uv run python "$D/goals.py" "$2" "$OUT/goals.jsonl" "$3"); }
n=0; for i in $1; do
  if [ $((n % 2)) = 0 ]; then one "$HERE" "$i" new; one "$THERE" "$i" main; else one "$THERE" "$i" main; one "$HERE" "$i" new; fi
  n=$((n + 1))
done
uv run python "$D/goalstab.py" "$OUT/goals.jsonl" > "$OUT/table.txt"; cat "$OUT/table.txt"
