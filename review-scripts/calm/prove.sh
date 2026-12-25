#!/bin/sh
# prove.sh BEFORE MAIN: this branch's tests on the product code before its last commit (red), all of them on this branch (green), then each planted fault (mutants.py)
export SP2_NO_JOBDESK='cloud session: no jobdesk'
T="tests/test_heard.py tests/test_plate_pose_history.py tests/test_balance_heard.py tests/test_balance_sensing.py tests/test_sense_ball.py tests/test_host_trim.py"
run() { sh tools/test-one.sh "$2" > "$OUT/$1-$(basename "$2").txt" 2>&1; echo "$1: $2 rc=$? $(grep -E '^[0-9]+ (passed|failed)' "$OUT/$1-$(basename "$2").txt" | tail -1)" >> "$OUT/rc.txt"; }
git checkout -q "$1" -- host
# (what the tests' own loop calls and that code has not: so a red one is red for what the code does)
printf '\nSTREAM_OMEGA = 135.0\n\n\ndef ask(*_):\n    pass\n' >> host/session/heard.py
printf '\nHost.asked = None\n' >> host/session/host.py
for f in $T; do run before "$f"; done
git checkout -q HEAD -- host control
for f in $T tests/test_require_on_settle.py; do run after "$f"; done
cat "$OUT/rc.txt"
uv run python review-scripts/calm/mutants.py > "$OUT/mutants.txt" 2>&1; rc=$?
cat "$OUT/mutants.txt"; exit $rc
