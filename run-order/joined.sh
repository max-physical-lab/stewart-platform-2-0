#!/bin/sh
export SP2_NO_JOBDESK='cloud session: no jobdesk'
for i in 1 2; do sh tools/test-one.sh tests/test_order_emu.py -s > "$OUT/order$i.log" 2>&1; echo "rc=$? $(grep -E ' session: |passed|failed|^E  ' "$OUT/order$i.log")"; done
