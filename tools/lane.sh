#!/bin/sh
# sh tools/lane.sh [-m GB] <n> <command …>: a heavy job (npm run space, a sim,
# a diagnostic, a suite) on this machine, in the lane: n = the processes it
# runs that load the sim stack (exported as its SP2_WORKERS, space/cores.py;
# pytest -n 2 is 2), GB = what each holds at its peak: -m, else SP2_LANE_GB,
# else by the caller's checkout ($PWD): 1 if its HEAD has balance/visual.py,
# else 3 (an older branch, or not a checkout). EVERY process that loads the
# sim stack goes through the lane, single-file pytest included.
#
# Memory sets the lane, not cores. The lane holds RAM − 6 GB (the system and
# the sessions keep 6), in half-GB slots: SP2_LANE_SLOTS, else 2·(RAM − 6),
# 20 on 16 GB oscar; a job takes ⌈2·n·GB⌉ of them. A sim process held
# 2.1–2.6 GB until the plant and the host's dynamics dropped the visual
# meshes (balance/visual.py, host/dynamics.py: Plant('golf') 941 → 108 MB);
# a live session with the camera is now ~1 GB at its peak (measured with
# `footprint`). A branch cut before that (3d3dc1f) still holds 2.5 GB a
# process: the default reads which one the caller runs.
#
# A slot is a lock file, $SP2_LANE_DIR/<i>.lock, held by lockf(1) (flock) for
# the job's life: a crash or a kill frees it. The old lanes count while
# anyone holds them: the 3-GB slots /tmp/sp2-lane/<0-2>.lock as 6 slots each,
# the single lock /tmp/sp2-heavy.lock as 24 (both read twice 0.2 s apart: not
# another waiter's probe). Niced (10): the sessions' own work and the live twin
# come first. A compound command goes in sh -c '…'. Waiters queue in arrival
# order ($SP2_LANE_DIR/queue, a ticket a waiter: <epoch>-<pid>-<slots>, a dead
# one's skipped): the oldest takes its slots as soon as they are free, a
# younger one only from what is left after the oldest's need.
#
#   sh tools/lane.sh 2 npm run space
#   sh tools/lane.sh 1 uv run python diag.py
#   sh tools/lane.sh -m 2 1 uv run python big.py   # a process known to hold 2 GB
set -u
usage() { echo "usage: sh tools/lane.sh [-m GB] <processes ≥ 1> <command …>  (a && b: sh -c 'a && b')" >&2; exit 2; }
if [ -n "${SP2_LANE_GB:-}" ]; then
  gb=$SP2_LANE_GB
elif git -C "$PWD" cat-file -e HEAD:balance/visual.py 2>/dev/null; then
  gb=1  # the caller's checkout has the plant without the visual meshes
else
  gb=3  # a branch from before 3d3dc1f, or not a checkout: 2.5 GB a process
fi
if [ "${1:-}" = -m ]; then [ $# -ge 2 ] || usage; gb=$2; shift 2; fi
case $gb in '' | *[!0-9.]* | .*) usage ;; esac
case ${1:-} in '' | *[!0-9]* | 0*) usage ;; esac
p=$1; shift
[ $# -gt 0 ] || usage
n=$(awk -v p="$p" -v g="$gb" 'BEGIN { x = 2 * p * g; printf "%d", (x == int(x)) ? x : int(x) + 1 }')
[ "$n" -ge 1 ] || usage
if [ -z "${SP2_LANE_SLOTS:-}" ]; then
  SP2_LANE_SLOTS=$((2 * ($(sysctl -n hw.memsize) / 1073741824 - 6)))
  [ "$SP2_LANE_SLOTS" -ge 2 ] || SP2_LANE_SLOTS=2
fi
N=$SP2_LANE_SLOTS
dir=${SP2_LANE_DIR:-/tmp/sp2-lane-gb}
old=${SP2_LANE_OLD:-/tmp/sp2-lane}
legacy=${SP2_LANE_LEGACY:-/tmp/sp2-heavy.lock}
[ "$n" -le "$N" ] || { echo "lane: $n slots ($p × $gb GB), the lane has $N" >&2; exit 2; }
mkdir -p "$dir/queue"

held() {  # held <lock>: by a job, not by another waiter's probe (two tries 0.2 s apart)
  ! lockf -k -s -t 0 "$1" true && { sleep 0.2; ! lockf -k -s -t 0 "$1" true; }
}
# The job as lockf runs it: its own exit status 75 (lockf's "held") becomes 1.
set -- nice -n 10 env SP2_WORKERS="$p" sh -c '"$@"; r=$?; [ $r -ne 75 ] || r=1; exit $r' lane "$@"
t0=$(date +%s)
me="$dir/queue/$t0-$$-$n"
trap 'rm -f "$me"' EXIT
trap 'exit 130' INT TERM
said=
ahead() {  # the need of the oldest live waiter queued before this one (0: none)
  for t in $(ls "$dir/queue" | sort -t- -k1,1n -k2,2n); do
    [ "$dir/queue/$t" != "$me" ] || { echo 0; return; }
    q=${t#*-}
    if kill -0 "${q%-*}" 2>/dev/null; then echo "${t##*-}"; return; fi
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
  for o in 0 1 2; do [ ! -e "$old/$o.lock" ] || ! held "$old/$o.lock" || spare=$((spare - 6)); done
  ! held "$legacy" || spare=$((spare - 24))
  if [ "$spare" -ge $((n + $(ahead))) ]; then
    pick=$(echo $free | cut -d ' ' -f "1-$n")
    echo "lane: $n of $N slots ($p × $gb GB) after $(($(date +%s) - t0)) s" >&2
    rm -f "$me"  # running: no longer in the way of the queue
    # Each slot one lockf around the next (no wait: a slot taken since the scan is 75, scan again).
    (for s in $pick; do set -- lockf -k -s -t 0 "$dir/$s.lock" "$@"; done; exec "$@")
    r=$?
    [ $r -eq 75 ] || exit $r
  elif [ -z "$said" ]; then
    echo "lane: waiting for $n of $N slots ($p × $gb GB; $spare free)" >&2
    said=1
  fi
  sleep 2
done
