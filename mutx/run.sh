#!/bin/sh
# sh mutx/run.sh "TESTS" FAULT...: throw-away; each fault on a copy of the tree (big folders linked), the tests on it with 2 workers
T=$1; shift; [ -f "$T" ] && case $T in *kept10) T=$(cat "$T");; esac; W=$PWD; PY=$(uv run --no-sync python -c "import sys; print(sys.executable)")
for f in "$@"; do
  D=$(cd "$(mktemp -d)" && pwd -P)
  for e in *; do case $e in web|cad|docs|bench|firmware|rtcore|node_modules) ln -s "$W/$e" "$D/$e" ;; mutx) ;; *) cp -R "$e" "$D/$e" ;; esac; done
  [ $f = NONE ] || (cd $D && patch -s -p1) < mutx/p/$f.patch || echo "$f: patch failed"
  (cd $D && PYTHONDONTWRITEBYTECODE=1 SP2_NO_JOBDESK='mutx planted-fault proof on a throw-away copy' $PY -m pytest -q -p no:cacheprovider -m "not timing" -n 2 --timeout 60 --tb=short $T > log 2>&1)
  echo "== $f $(tail -1 $D/log)"; grep -E "refused|error|Error|Usage|not found|ImportError|ModuleNotFound" $D/log | head -5 | sed "s/^/LOGgrep /"; grep -E "^FAILED|^ERROR" $D/log | sed 's/ - .*//;s/.*:://' | cut -c1-110 | head -14; [ -n "$V" ] && grep -E "^E  |Error" $D/log | cut -c1-900 | head -20
  rm -rf $D
done
