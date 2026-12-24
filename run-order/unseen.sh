#!/bin/sh
# K/N of the test files the branch's green record leaves out: sh run-order/unseen.sh K N; OUT: logs and table
export SP2_NO_JOBDESK='cloud session: no jobdesk'
if [ "$1" = one ]; then b=$(basename "$2" .py); timeout 240 sh tools/test-one.sh "$2" > "$OUT/$b.log" 2>&1; echo "rc=$? $b $(tail -1 "$OUT/$b.log" | cut -c1-120)"; exit 0; fi
awk -v k="$1" -v n="$2" 'NR%n==k' run-order/unseen.txt | xargs -P4 -I{} sh "$0" one {}
