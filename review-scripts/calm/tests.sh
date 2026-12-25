#!/bin/sh
# tests.sh FILE...: each file by itself, its output in $OUT and its code in $OUT/rc.txt
export SP2_NO_JOBDESK='cloud session: no jobdesk'
for f in "$@"; do sh tools/test-one.sh "$f" > "$OUT/$(basename "$f").txt" 2>&1; echo "$f rc=$?" >> "$OUT/rc.txt"; done
cat "$OUT/rc.txt"
