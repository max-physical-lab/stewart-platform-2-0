#!/bin/sh
# red and green of the recorder's fix, then the red test at the rate commit, its parent, and the parent with only the rate changed
set -u
FIX=$1; OLD=$2; export SP2_NO_JOBDESK='cloud session: no jobdesk'
t() { # t <label> <times> <file> [flags]
  l=$1; n=$2; f=$3; shift 3; ok=0; bad=0
  for i in $(seq "$n"); do
    if sh tools/test-one.sh "$f" "$@" >"$OUT/$l-$i.txt" 2>&1; then ok=$((ok+1)); else bad=$((bad+1)); fi
  done
  echo "$l: $ok green, $bad red $(grep -hE '^E +AssertionError' "$OUT/$l"-*.txt | cut -c1-120 | sort | uniq -c | tr '\n' ';')" | tee -a "$OUT/summary"
}
K=test_rezero_while_off_and_stopped
git checkout -q "$OLD" -- tests/emufix.py
t old-recorder-unit 1 tests/test_emufix.py
t old-recorder-rezero 4 tests/test_rezero.py -k $K
t old-recorder-enable 4 tests/test_real_enable_emu.py
git checkout -q "$FIX" -- tests/emufix.py
t new-recorder-unit 1 tests/test_emufix.py
t new-recorder-rezero 6 tests/test_rezero.py -k $K
t new-recorder-rezero-file 1 tests/test_rezero.py
t new-recorder-enable 4 tests/test_real_enable_emu.py
t new-recorder-brake 2 tests/test_brake_emu.py
git checkout -q --detach b815b0450^ && sh tools/bootstrap.sh >"$OUT/bootstrap-parent.txt" 2>&1
t parent 3 tests/test_rezero.py -k $K
sed -i 's/parse("emu"), scale=0.25, emu=powered({"plant": "crude"/parse("emu"), scale=1.0, emu=powered({"plant": "crude"/' tests/emufix.py; git diff --stat | cat >>"$OUT/summary"
t parent-at-rate-1 3 tests/test_rezero.py -k $K
git checkout -q -- tests/emufix.py; git checkout -q --detach b815b0450
t rate-commit 3 tests/test_rezero.py -k $K
cat "$OUT/summary"
