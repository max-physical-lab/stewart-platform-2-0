#!/bin/sh
W=$PWD; PY=$(uv run --no-sync python -c "import sys; print(sys.executable)")
D=$(cd "$(mktemp -d)" && pwd -P)
for e in *; do case $e in web|cad|docs|bench|firmware|rtcore|node_modules) ln -s "$W/$e" "$D/$e" ;; mutx) ;; *) cp -R "$e" "$D/$e" ;; esac; done
T=$(cat mutx/kept10)
cd $D
run() { echo "--- $1"; shift; SP2_NO_JOBDESK='mutx dbg' $PY -m pytest -q -p no:cacheprovider -m 'not timing' "$@" > log 2>&1; echo "rc=$? $(tail -1 log)"; }
run A-kept10-noN $T
run C-single-N2 -n 2 tests/test_stop_rule.py
run D-kept10-N2-notimeout -n 2 $T
run E-kept10-N2-notb -n 2 --timeout 60 $T
