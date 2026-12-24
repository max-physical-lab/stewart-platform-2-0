#!/bin/sh
# sh review-scripts/path/files.sh OUT FILE...: each test file on its own, its output kept
out=$1; shift; bad=0
export SP2_NO_JOBDESK="cloud session: no jobdesk"
for f in "$@"; do sh tools/test-one.sh tests/$f.py > "$out/$f.txt" 2>&1; rc=$?; echo "$f rc $rc: $(grep -E "passed|failed|error" "$out/$f.txt" | tail -1 | cut -c1-200)"; [ $rc = 0 ] || bad=1; done; exit $bad
