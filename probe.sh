#!/bin/sh
# sh probe.sh OUT unit|emu : the files the last change reaches, or the emulator scenarios
export SP2_NO_JOBDESK='cloud session: no jobdesk'
one() { n=$(echo "$2" | tr -c 'A-Za-z0-9_\n' '-' | cut -c1-110); uv run pytest -q -s -p no:cacheprovider -m 'not timing' "$2" >"$1/$n$3.txt" 2>&1; echo "rc=$? $2$3" >>"$1/summary.txt"; }
if [ "$2" = one ]; then one "$1" "$3"; exit 0; fi
if [ "$2" = unit ]; then tr '\n' '\0' <reach.txt | xargs -0 -P4 -n1 sh probe.sh "$1" one; fi
if [ "$2" = emu ]; then
  one "$1" tests/test_probe_record_emu.py
  for i in 1 2 3 4; do one "$1" tests/test_run_replaced_emu.py "-$i"; done
fi
cat "$1/summary.txt"
