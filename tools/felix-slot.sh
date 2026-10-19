#!/bin/sh
# sh felix-slot.sh '<command>': run on felix in one of SLOTS run slots
# (tools/felix-run.sh ships it there). Each slot gets 1/(2·SLOTS) of the cores
# (SP2_WORKERS, space/cores.py); with every slot busy it waits for one to free.
# Without this each run took every core: eight side by side drove the load to
# 50-76 on 8 cores, the suites (their own lane, tools/felix-test.sh) timed out
# in the queue and timing-sensitive tests failed.
set -u
SLOTS=2
SP2_WORKERS=$(( $(sysctl -n hw.ncpu) / (2 * SLOTS) ))  # the other half: the suite lane (tools/felix-test.sh)
export SP2_WORKERS
said=
while :; do
  s=0
  while [ $s -lt $SLOTS ]; do
    # lockf exits 75 when the slot is held: the command's own 75 is mapped to 1.
    lockf -k -t 0 /tmp/sp2-run.$s.lock sh -c 'sh -c "$1"; r=$?; [ $r -ne 75 ] || r=1; exit $r' _ "$1"
    r=$?
    [ $r -eq 75 ] || exit $r
    s=$((s + 1))
  done
  [ -n "$said" ] || { echo "felix-run: queued, all $SLOTS run slots busy" >&2; said=1; }
  sleep 15
done
