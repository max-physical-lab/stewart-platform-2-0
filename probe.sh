#!/bin/sh
# sh probe.sh OUT : the replaced-run scenarios four times alone, then eight times four at once
export SP2_NO_JOBDESK='cloud session: no jobdesk'
one() { uv run pytest -q -s -p no:cacheprovider tests/test_run_replaced_emu.py >"$1/rep-$2.txt" 2>&1; echo "rc=$? $2" >>"$1/summary.txt"; }
if [ -n "$2" ]; then one "$1" "$2"; exit 0; fi
for i in 1 2 3 4; do one "$1" "alone-$i"; done
printf 'four-%s\n' 1 2 3 4 5 6 7 8 | xargs -P4 -n1 sh probe.sh "$1"
for t in tests/test_client_runs.py tests/test_run_replaced.py tests/test_real_scripts.py tests/test_balltest_emu.py; do uv run pytest -q -p no:cacheprovider -m 'not timing' $t >"$1/$(basename $t).txt" 2>&1; echo "rc=$? $t" >>"$1/summary.txt"; done
cat "$1/summary.txt"
