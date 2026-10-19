#!/bin/sh
# sh tools/lane.sh <n> <command …>: a heavy job (npm run space, a sim, a
# diagnostic, a suite) on this machine, in n of the lane's slots; n = the
# processes it runs that load the sim stack (exported as its SP2_WORKERS,
# space/cores.py; pytest -n 2 is 2). A job starts as soon as n slots are free
# at once, so a 1-process diagnostic runs beside a wide job instead of queuing
# behind it (the old lane, one lock for every job, held ten 1-process jobs
# behind a 47-min space run).
#
# Memory sets the slots, not cores: each process that loads the sim stack (a
# pytest worker, mech.sim, host.perf) holds 2.1–2.6 GB and grows, and 16 GB oscar
# went 14 GB into swap (load 85) with ~8 of them; with 4 slots plus the sessions
# it ran out of memory and took the Claude app down. SP2_LANE_SLOTS, else
# (RAM − 6 GB for the system and the sessions) / 3 GB, at least 1, at most the
# cores: 3 on oscar. A long job takes at most N − 1 (npm run space: 2), so a
# diagnostic still fits beside it. EVERY process that loads the sim stack goes
# through the lane, single-file pytest included.
#
# A slot is a lock file, $SP2_LANE_DIR/<i>.lock, held by lockf(1) (flock) for
# the job's life: a crash or a kill frees it. The old single lock
# (/tmp/sp2-heavy.lock, `lockf -k /tmp/sp2-heavy.lock env SP2_WORKERS=4 …`)
# still counts as 4 slots while anyone holds it. Niced (10): the sessions'
# own work and the live twin come first. A compound command goes in
# sh -c '…'. Waiters queue in arrival order ($SP2_LANE_DIR/queue, a ticket
# a waiter: <epoch>-<pid>-<n>, a dead one's skipped): the oldest takes its
# slots as soon as they are free, a younger one only from what is left after
# the oldest's need — a 2-slot job is not starved by 1-slot jobs that keep
# fitting into each slot it frees.
#
#   sh tools/lane.sh 2 npm run space
#   sh tools/lane.sh 1 uv run python diag.py
#   sh tools/lane.sh 2 sh -c 'npm run build && npm run servo'
set -u
usage() { echo "usage: sh tools/lane.sh <slots ≥ 1> <command …>  (a && b: sh -c 'a && b')" >&2; exit 2; }
case ${1:-} in '' | *[!0-9]* | 0*) usage ;; esac
n=$1; shift
[ $# -gt 0 ] || usage
if [ -z "${SP2_LANE_SLOTS:-}" ]; then
  gb=$(($(sysctl -n hw.memsize) / 1073741824)) cores=$(sysctl -n hw.ncpu)
  SP2_LANE_SLOTS=$(((gb - 6) / 3))  # 3 GB a slot
  [ "$SP2_LANE_SLOTS" -ge 1 ] || SP2_LANE_SLOTS=1
  [ "$SP2_LANE_SLOTS" -le "$cores" ] || SP2_LANE_SLOTS=$cores
fi
N=$SP2_LANE_SLOTS
dir=${SP2_LANE_DIR:-/tmp/sp2-lane}
legacy=${SP2_LANE_LEGACY:-/tmp/sp2-heavy.lock}
LEGACY_SLOTS=4
[ "$n" -le "$N" ] || { echo "lane: $n slots, the lane has $N" >&2; exit 2; }
mkdir -p "$dir/queue"

# The job as lockf runs it: its own exit status 75 (lockf's "held") becomes 1.
set -- nice -n 10 env SP2_WORKERS="$n" sh -c '"$@"; r=$?; [ $r -ne 75 ] || r=1; exit $r' lane "$@"
t0=$(date +%s)
me="$dir/queue/$t0-$$-$n"
trap 'rm -f "$me"' EXIT
trap 'exit 130' INT TERM
said=
ahead() {  # the need of the oldest live waiter queued before this one (0: none)
  for t in $(ls "$dir/queue" | sort -t- -k1,1n -k2,2n); do
    [ "$dir/queue/$t" != "$me" ] || { echo 0; return; }
    p=${t#*-}
    if kill -0 "${p%-*}" 2>/dev/null; then echo "${t##*-}"; return; fi
    rm -f "$dir/queue/$t"  # its waiter is gone
  done
  echo 0
}
while :; do
  : >"$me"
  free= nfree=0 i=0
  while [ $i -lt "$N" ]; do
    lockf -k -s -t 0 "$dir/$i.lock" true && { free="$free $i"; nfree=$((nfree + 1)); }
    i=$((i + 1))
  done
  spare=$nfree
  # The old lane's job: 4 workers. Held twice 0.2 s apart: not another waiter's probe of it.
  lockf -k -s -t 0 "$legacy" true || { sleep 0.2; lockf -k -s -t 0 "$legacy" true; } || spare=$((nfree - LEGACY_SLOTS))
  if [ "$spare" -ge $((n + $(ahead))) ]; then
    pick=$(echo $free | cut -d ' ' -f "1-$n")
    echo "lane: slots $pick of $N after $(($(date +%s) - t0)) s" >&2
    rm -f "$me"  # running: no longer in the way of the queue
    # Each slot one lockf around the next (no wait: a slot taken since the scan is 75, scan again).
    (for s in $pick; do set -- lockf -k -s -t 0 "$dir/$s.lock" "$@"; done; exec "$@")
    r=$?
    [ $r -eq 75 ] || exit $r
  elif [ -z "$said" ]; then
    echo "lane: waiting for $n of $N slots ($spare free)" >&2
    said=1
  fi
  sleep 2
done
