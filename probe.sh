#!/bin/sh
# sh probe.sh OUT : the files the folded change reaches, then its tests on a copy without it (3 red wanted)
export SP2_NO_JOBDESK='cloud session: no jobdesk'
one() { n=$(echo "$2" | tr -c 'A-Za-z0-9_\n' '-' | cut -c1-110); uv run pytest -q -s -p no:cacheprovider -m 'not timing' "$2" >"$1/$n.txt" 2>&1; echo "rc=$? $2" >>"$1/summary.txt"; }
if [ "$2" = one ]; then one "$1" "$3"; exit 0; fi
tr '\n' '\0' <reach.txt | xargs -0 -P4 -n1 sh probe.sh "$1" one
git apply planted.patch && mkdir -p "$1/planted" && one "$1/planted" tests/test_run_replaced.py && one "$1/planted" tests/test_routinerun.py
cat "$1/planted/summary.txt"
