#!/bin/sh
# mut.sh OUT N: the Python faults, four at a time, each lane its own copy of the tree
set -eu
O=$1; N=$2; R=$(pwd)
one() {
    k=$1; w=$(mktemp -d); tar -c --exclude=./rtcore/target --exclude=./node_modules --exclude=./.venv . | tar -x -C "$w"
    [ -d "$R/node_modules" ] && ln -s "$R/node_modules" "$w/node_modules"
    cd "$w"; TSL_PY="$R/.venv/bin/python" "$R/.venv/bin/python" tsl/mut.py py "$k-$((k + 1))" > "$O/py-$k" 2>&1; rm -rf "$w"
}
if [ "$N" = one ]; then one "$3"; exit; fi
seq 0 $((N - 1)) | xargs -P4 -I{} sh tsl/mut.sh "$O" one {}
cat "$O"/py-* > "$O/py"; grep -A1 -E "^(RED|GREEN)" "$O/py" | grep -v -- -- || true
