#!/bin/sh
# sh crl/run.sh P FILE [-k EXPR]: every test of FILE on its own, P at a time, each with its own log and rc in $OUT
export SP2_NO_JOBDESK='cloud session: no jobdesk' OUT=${OUT:-/tmp/crl-out}
mkdir -p "$OUT"; P=$1; shift
uv run pytest -q -p no:cacheprovider -m 'not timing' --collect-only "$@" > "$OUT/collect.log" 2>&1 || { echo "COLLECTION FAILED"; tail -30 "$OUT/collect.log"; exit 3; }
grep '::' "$OUT/collect.log" > "$OUT/ids"
wc -l < "$OUT/ids"
tr '\n' '\0' < "$OUT/ids" | xargs -0 -P"$P" -I{} sh -c '
  n=$(printf %s "$1" | sed "s/.*:://" | tr -c "A-Za-z0-9_\n" "-")
  s=$(date +%s); timeout 900 uv run pytest -q -p no:cacheprovider -m "not timing" -s "$1" > "$OUT/$n.log" 2>&1; rc=$?
  echo "rc=$rc $(( $(date +%s) - s ))s $n" | tee -a "$OUT/results"' _ {}
sort "$OUT/results" > "$OUT/r"; mv "$OUT/r" "$OUT/results"
echo "== prints"; grep -hE "^\.?(train seed|the gap|seed|states|put-down|over a trial|after camd|slow|put-down, the|a move over|\.?seed)|^\.?states" "$OUT"/*.log
echo "== failures"; grep -hE "^E  " "$OUT"/*.log | cut -c1-400 | head -80
! grep -qv "^rc=0" "$OUT/results"
