#!/bin/sh
# rest.sh NAME...: test files the gate's depth-2 selection leaves out, in one go
export SP2_NO_JOBDESK='cloud session: no jobdesk'
f=""; for n in "$@"; do f="$f tests/test_$n.py"; done
uv run pytest -q -n 4 --dist loadfile -p no:cacheprovider -m "not timing" $f > "$OUT/all.txt" 2>&1; echo "rc $?"; grep -E "^(FAILED|ERROR|E  )|passed|failed" "$OUT/all.txt" | cut -c1-300
