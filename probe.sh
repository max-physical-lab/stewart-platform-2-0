#!/bin/sh
# sh probe.sh OUT unit|emu
export SP2_NO_JOBDESK='cloud session: no jobdesk'
out=$1
one() { n=$(echo "$2" | tr -c 'A-Za-z0-9_\n' '-' | cut -c1-110); uv run pytest -q -s -p no:cacheprovider -m 'not timing' "$2" >"$1/$n.txt" 2>&1; echo "rc=$? $2" >>"$1/summary.txt"; }
if [ "$2" = one ]; then one "$1" "$3"; exit 0; fi
if [ "$2" = lint ]; then
  npm run lint >"$out/lint.txt" 2>&1; echo "rc=$? lint" >>"$out/summary.txt"
elif [ "$2" = reach ]; then
  awk -v i="$3" -v k="$4" 'NR%k==i' reach.txt | tr '\n' '\0' | xargs -0 -P4 -n1 sh probe.sh "$out" one
elif [ "$2" = unit ]; then
  for f in tests/test_client_runs.py tests/test_recalibrate.py tests/test_recvideo.py tests/test_run_replaced.py tests/test_trial_finish.py; do one "$out" "$f"; done
  git apply lockonly.patch && mkdir -p "$out/lockonly" && one "$out/lockonly" tests/test_recvideo.py; cat "$out/lockonly/summary.txt" >>"$out/summary.txt"
else
  { uv run pytest -q --collect-only -p no:cacheprovider -m 'not timing' tests/test_probe_record_emu.py tests/test_run_replaced_emu.py | grep '::'; } | tr '\n' '\0' | xargs -0 -P4 -n1 sh probe.sh "$out" one
fi
grep -h PROBE "$out"/*.txt >"$out/probe.txt" || true
cat "$out/summary.txt"
