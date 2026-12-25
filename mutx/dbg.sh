#!/bin/sh
W=$PWD; PY=$(uv run --no-sync python -c "import sys; print(sys.executable)")
D=$(cd "$(mktemp -d)" && pwd -P); echo "W=$W D=$D PY=$PY"
for e in *; do case $e in web|cad|docs|bench|firmware|rtcore|node_modules) ln -s "$W/$e" "$D/$e" ;; mutx) ;; *) cp -R "$e" "$D/$e" ;; esac; done
T=$(cat mutx/kept10); echo "T=[$T]"
(cd $D && PYTHONDONTWRITEBYTECODE=1 SP2_NO_JOBDESK='mutx dbg' $PY -m pytest -q -p no:cacheprovider -m "not timing" -n 2 --timeout 60 --tb=short $T > log 2>&1); echo "rc=$?"; head -n 30 $D/log
