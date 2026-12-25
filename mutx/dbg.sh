#!/bin/sh
W=$PWD; PY=$(uv run --no-sync python -c "import sys; print(sys.executable)")
D=$(cd "$(mktemp -d)" && pwd -P)
for e in *; do case $e in web|cad|docs|bench|firmware|rtcore|node_modules) ln -s "$W/$e" "$D/$e" ;; mutx) ;; *) cp -R "$e" "$D/$e" ;; esac; done
T=$(cat mutx/kept10)
cd $D
run() { name=$1; shift; echo "--- $name"; SP2_NO_JOBDESK='mutx dbg' $PY -m pytest -q -p no:cacheprovider -m 'not timing' "$@" > log 2>&1; echo "rc=$?"; head -n 12 log; }
run A-kept10-noN $T
run F-kept10-N2-noaddopts -o addopts= -n 2 $T
run G-two-files-N2 -n 2 tests/test_stop_rule.py tests/test_real_stop_epoch.py
