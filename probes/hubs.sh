#!/bin/sh
# hubs.sh TESTS SPEC[,SPEC…]  (SPEC: seed/truth[/roll+pitch]) : one emulated machine a SPEC side by side, several ball tests on it (lab/hub.py), then a line a test
export SP2_NO_JOBDESK='cloud session: no jobdesk'
T=$1; SCALE=${SCALE:-0.5}
uv run python -c 'from evals.servedbalance import build_daemon; build_daemon()' > $OUT/build.log 2>&1
n=0
for s in $(echo $2 | tr ',' ' '); do
  n=$((n+1)); seed=$(echo $s | cut -d/ -f1); truth=$(echo $s | cut -d/ -f2); lean=$(echo $s | cut -d/ -f3 -s | tr '+' ',')
  (HBE_LEAN=$lean uv run python lab/hub.py today $T $seed $truth --scale $SCALE -o $OUT/h$n.jsonl > $OUT/h$n.log 2>&1) &
  sleep 5
done
wait
uv run python probes/hubtab.py $OUT/h*.jsonl > $OUT/table.txt 2>&1
rm -f $OUT/*.npz
