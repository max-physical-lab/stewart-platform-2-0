#!/bin/sh
W=$PWD; D=$(cd "$(mktemp -d)" && pwd -P); echo "W=$W D=$D"
for e in *; do case $e in web|cad|docs|bench|firmware|rtcore|node_modules) ln -s "$W/$e" "$D/$e" ;; mutx) ;; *) cp -R "$e" "$D/$e" ;; esac; done
cd $D && pwd && ls tests/test_stop_rule.py conftest.py pyproject.toml
PY=$(cd $W && uv run --no-sync python -c "import sys; print(sys.executable)"); echo "PY=$PY"
SP2_NO_JOBDESK='mutx dbg' $PY -m pytest --collect-only -q -p no:cacheprovider -m 'not timing' tests/test_stop_rule.py 2>&1 | head -n 40
