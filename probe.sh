#!/bin/sh
export SP2_NO_JOBDESK='cloud session: no jobdesk'
for i in 1 2 3 4 5 6; do uv run pytest -q -s -p no:cacheprovider tests/test_run_replaced_emu.py -k "session_that_goes" >"$1/tear-$i.txt" 2>&1; echo "rc=$? fixed $i" >>"$1/summary.txt"; done
cp before.txt tests/test_run_replaced_emu.py; grep -c AbsentMachine tests/test_run_replaced_emu.py >>"$1/summary.txt"
for i in 1 2 3 4 5 6; do uv run pytest -q -s -p no:cacheprovider tests/test_run_replaced_emu.py -k "session_that_goes" >"$1/before-$i.txt" 2>&1; echo "rc=$? before $i" >>"$1/summary.txt"; done
cat "$1/summary.txt"
