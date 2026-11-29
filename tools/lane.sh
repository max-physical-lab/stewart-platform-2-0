#!/bin/sh
# sh tools/lane.sh [-m GB] <n> <command …>: a heavy job (npm run space, a sim,
# a diagnostic, a suite) on this machine, in the lane: n = the processes it
# runs that load the sim stack (exported as its SP2_WORKERS, space/cores.py;
# pytest -n 2 is 2), GB = what each holds at its peak: -m, else SP2_LANE_GB,
# else by the caller's checkout ($PWD): 1 if its HEAD has balance/visual.py,
# else 3 (an older branch, or not a checkout). EVERY process that loads the
# sim stack goes through the lane, single-file pytest included.
#
# Memory sets the lane, not cores. The lane holds RAM − SP2_LANE_RESERVE GB (default 4: the system and
# the sessions keep them), in half-GB slots: SP2_LANE_SLOTS, else 2·(RAM − reserve), 24 on a 16 GB
# Mac (oscar, felix); a job takes ⌈2·n·GB⌉ of them. SP2_LANE_CAP, when set, caps the slots. The slots
# count the lane's own jobs only; what else uses memory (a multi-hour RL run, the sessions) is read
# from the machine: a job of n slots (n/2 GB) is admitted only when the available memory
# (plat_availgb, tools/plat.sh) less n/2 GB stays at or above SP2_LANE_FLOOR_GB (default 2);
# otherwise it waits in the queue like a slot wait, and says why once. A request that would not be admitted even with every lane job ended
# (available + what the running jobs are charged < n/2 GB + the floor) is not queued for ever: after SP2_LANE_NEVER_S s (60) of that, exit 76 with
# the numbers and the largest -m / n that fits (tools/lane-mem.sh never_gate). What a RUNNING job holds is measured, not
# taken from its -m (2026-10-24: 4 jobs declared 2.5 GB, held 3.3 GB, all admitted, oscar at load 128 / 8.9 GB swap):
# tools/lane-mem.sh charges max(declared, RSS of its process tree), a young job its declared size plus a ramp
# allowance, and `--memguard`, a watchdog started like `--guard`, SIGSTOPs the newest job's tree when the machine
# runs out of memory or pages and SIGCONTs it when there is room (docs/compute.md). A sim process held
# 2.1–2.6 GB until the plant and the host's dynamics dropped the visual
# meshes (balance/visual.py, host/dynamics.py: Plant('golf') 941 → 108 MB);
# a live session with the camera now peaks at 0.66–0.73 GB (1.5–1.6 GB with the
# meshes; `footprint`). A branch cut before that (3d3dc1f) still holds 2.5 GB
# a process: the default reads which one the caller runs.
#
# A slot is a lock file, $SP2_LANE_DIR/<i>.lock, held by lockf(1) (flock) for
# the job's life: a crash or a kill frees it. Niced (10): the sessions' own
# work and the live twin come first. A compound command goes in sh -c '…'.
# Waiters queue in arrival order ($SP2_LANE_DIR/queue, a ticket a waiter:
# <key>-<pid>-<slots>, a dead one's skipped): the oldest takes its slots as
# soon as they are free, a younger one only from what is left after the
# oldest's need. The key is the arrival epoch plus SP2_LANE_PRIO (default 1)
# x 10^10: a job of a lower priority number goes before every waiting job of a higher one (a
# gate before the batch's jobs), arrival order within a number. Waiting is all it does: a job
# that runs is never stopped for a newer one.
#
# The AWS box's lane (SP2_LANE_MEMGB = the GB its jobs may hold, set by tools/cloud-job.sh) is
# counted in memory like this one, not in vCPUs: slots are half GB of that RAM, a process takes
# max(its GB, its share of the vCPUs = 2 processes a vCPU) of them, so a job that does not fit
# waits whoever holds the RAM, and the sum of the running jobs' peaks never exceeds it.
#
# The old lanes (copies of this script in older worktrees) count while held:
# each of the 3-GB lane's slots /tmp/sp2-lane/<0-9>.lock as 6, the single lock
# /tmp/sp2-heavy.lock as 24 (both read twice 0.2 s apart: not another waiter's
# probe). The old copies cannot see this lane, so a guard (`--guard`, one per
# lane, its own session, started by any job or waiter, gone 5 s after the
# lane empties) holds the old lane's free slot files while this lane has no
# room for an old job (6 slots) beside its queue's head: the old copies find
# their lane full. Its holds ($SP2_LANE_DIR/guard/<i> names the guard) are not
# counted. It never waits on a lock: no cycle with the jobs or the old copies.
#
# Local by default (user, 2026-10-23: oscar and felix are full lanes, memory-gated; felix's through
# tools/felix-run.sh). This script only ever queues HERE: `sh tools/run.sh` (same arguments) puts the job on whichever Mac has room, asking
# `lane.sh --room [-m GB] <n>` (one line: would it be admitted now, else how many GB short; nothing started). The AWS box (tools/cloud-up.sh) takes the job only when asked, SP2_CLOUD=1
# (reserved for the formal RL phase): tools/lane-remote.sh ships the caller's checkout (@work), runs
# the command in the caller's cwd under the box's own lane (SP2_LANE_CPU: a slot a vCPU), streams the
# log, copies back what the job wrote. Here even with SP2_CLOUD=1: SP2_LOCAL=1 (set it on an RTF /
# timing measurement: host.perf, timeline scripts: another CPU would make the number meaningless;
# without SP2_CLOUD it is the default and only keeps the hint below); pytest -m timing; any
# infrastructure failure (one-line warning).
#
#   sh tools/lane.sh 2 npm run space
#   sh tools/lane.sh 1 uv run python diag.py
#   sh tools/lane.sh -m 2 1 uv run python big.py   # a process known to hold 2 GB
set -u
# A worktree's copy of this script is whatever its branch was cut with: 2026-10-20 sessions in old worktrees ran
# their stale lane.sh (old forward, no upload lock) beside the fixed one. Hand over to the main checkout's copy
# (and so its lane-remote.sh / cloud-ship.sh) when that differs from this one. The caller's $PWD, and with it the
# checkout detection and the forwarded tree, stay the caller's. Not on the box (its lane.sh is shipped there);
# SP2_LANE_MAIN is set by the hand-over itself (no loop) and by the lane's own tests, which run this very file.
_main=$HOME/project/max-physical-lab/stewart-platform-2-0/tools
if [ -z "${SP2_LANE_MAIN:-}" ] && [ -z "${SP2_ON_BOX:-}" ]; then  # (lane.sh, and the two files it sources: any of them stale hands over)
  for _f in lane.sh lane-mem.sh plat.sh; do
    if [ -f "$_main/$_f" ] && ! cmp -s "$_main/$_f" "$(dirname "$0")/$_f"; then SP2_LANE_MAIN=1 exec sh "$_main/lane.sh" "$@"; fi
  done
fi
. "$(dirname "$0")/plat.sh"  # ncpu, memgb: one spelling on Darwin and Linux (shipped beside lane.sh on the box)
usage() { echo "usage: sh tools/lane.sh [-m GB] <processes ≥ 1> <command …>  (a && b: sh -c 'a && b')" >&2; exit 2; }
if [ -z "${SP2_LANE_SLOTS:-}" ]; then
  if [ -n "${SP2_LANE_MEMGB:-}" ]; then  # the AWS box's lane: half GB of the RAM its jobs may hold
    SP2_LANE_SLOTS=$((2 * ${SP2_LANE_MEMGB%.*}))
  elif [ -n "${SP2_LANE_CPU:-}" ]; then  # a lane box without the RAM figure: a slot a vCPU
    SP2_LANE_SLOTS=$(plat_ncpu)
  else
    SP2_LANE_SLOTS=$(plat_laneslots)
  fi
fi
# SP2_LANE_CAP, when set, caps the slots here (an exported SP2_LANE_SLOTS too; the lane's own tests).
if [ -z "${SP2_LANE_CPU:-}" ] && [ -n "${SP2_LANE_CAP:-}" ] && [ "$SP2_LANE_SLOTS" -gt "$SP2_LANE_CAP" ]; then
  SP2_LANE_SLOTS=$SP2_LANE_CAP
fi
N=$SP2_LANE_SLOTS
dir=${SP2_LANE_DIR:-/tmp/sp2-lane-gb}
old=${SP2_LANE_OLD:-/tmp/sp2-lane}
legacy=${SP2_LANE_LEGACY:-/tmp/sp2-heavy.lock}
OLD="0 1 2 3 4 5 6 7 8 9"
mkdir -p "$dir/queue" "$dir/guard"
me=
over=0 unreal=0 charged=0 memacc=  # tools/lane-mem.sh: what the running jobs hold, and the watchdog (not on the AWS box: its lane counts its own RAM)
if [ -z "${SP2_LANE_CPU:-}" ] && [ -z "${SP2_LANE_MEMGB:-}" ]; then memacc=1; . "$(dirname "$0")/lane-mem.sh"; fi

held() {  # held <lock>: by a job, not by another waiter's probe (two tries 0.2 s apart)
  ! lockf -k -s -t 0 "$1" true && { sleep 0.2; ! lockf -k -s -t 0 "$1" true; }
}
ours() {  # ours <i>: the guard holds the old lane's slot <i>
  [ -s "$dir/guard/$1" ] && kill -0 "$(cat "$dir/guard/$1")" 2>/dev/null
}
scan() {  # free, nfree: this lane's free slots; spare: nfree less what the old lanes hold and what the running jobs hold beyond their -m
  free= nfree=0 i=0
  while [ $i -lt "$N" ]; do
    lockf -k -s -t 0 "$dir/$i.lock" true && { free="$free $i"; nfree=$((nfree + 1)); }
    i=$((i + 1))
  done
  spare=$nfree
  for o in $OLD; do [ ! -e "$old/$o.lock" ] || ours $o || ! held "$old/$o.lock" || spare=$((spare - 6)); done
  ! held "$legacy" || spare=$((spare - 24))
  [ -z "$memacc" ] || { lane_account; spare=$((spare - over)); }
}
ahead() {  # the need of the oldest live waiter queued before this one ($me; the guard: the head's)
  for t in $(ls "$dir/queue" | sort -t- -k1,1n -k2,2n); do
    [ "$dir/queue/$t" != "$me" ] || { echo 0; return; }
    q=${t#*-}
    if kill -0 "${q%-*}" 2>/dev/null; then echo "${t##*-}"; return; fi
    rm -f "$dir/queue/$t"  # its waiter is gone
  done
  echo 0
}
guard() {
  idle=0 pass=0
  while [ $idle -lt 5 ]; do
    pass=$((pass + 1)) && echo $pass >"$dir/guard.pass"  # (read by tests/test_lane.py: passes, not seconds, say the guard had its look)
    scan
    head=$(ahead)
    if [ "$nfree" -eq "$N" ] && [ "$head" -eq 0 ]; then idle=$((idle + 1)); else idle=0; fi
    if [ $idle -eq 0 ] && [ "$spare" -lt $((6 + head)) ]; then
      for o in $OLD; do
        if [ -e "$dir/guard/$o" ]; then  # held, unless its holder is gone
          ! lockf -k -s -t 0 "$old/$o.lock" true || rm -f "$dir/guard/$o"
        else  # the marker is written under the lock and removed before it frees
          lockf -k -s -t 0 "$old/$o.lock" sh -c 'echo "$2" >"$1"; while [ -e "$1" ] && kill -0 "$2"; do sleep 1; done
            rm -f "$1"' guard "$dir/guard/$o" $$ >/dev/null 2>&1 &
        fi
      done
    else
      rm -f "$dir/guard/"*
    fi
    sleep "${SP2_LANE_GUARD_TICK:-1}"
  done
  rm -f "$dir/guard/"*
}
guard_up() {  # one guard: started in its own session (the caller's process group may be killed under it)
  lockf -k -s -t 0 "$dir/guard.lock" true || return 0
  (perl -MPOSIX -e 'POSIX::setsid(); exec @ARGV' lockf -k -s -t 0 "$dir/guard.lock" sh "$0" --guard \
    </dev/null >/dev/null 2>&1 &)
}
[ "${1:-}" != --guard ] || { guard; exit 0; }
[ "${1:-}" != --memguard ] || { [ -z "$memacc" ] || memguard; exit 0; }  # (nothing to watch on the AWS box: a no-op, not usage)
room=; [ "${1:-}" != --room ] || { room=1; shift; }  # --room [-m GB] <n>: would it be admitted now? One line, nothing started (room_report, tools/lane-mem.sh; tools/run.sh)

if [ -n "${SP2_LANE_GB:-}" ]; then
  gb=$SP2_LANE_GB
elif git -C "$PWD" cat-file -e HEAD:balance/visual.py 2>/dev/null; then
  gb=1  # the caller's checkout has the plant without the visual meshes
else
  gb=3  # a branch from before 3d3dc1f, or not a checkout: 2.5 GB a process
fi
gb_set=${SP2_LANE_GB:-}
if [ "${1:-}" = -m ]; then [ $# -ge 2 ] || usage; gb=$2 gb_set=$2; shift 2; fi
case $gb in '' | *[!0-9.]* | .*) usage ;; esac
case ${1:-} in '' | *[!0-9]* | 0*) usage ;; esac
p=$1; shift
[ $# -gt 0 ] || [ -n "$room" ] || usage
if [ -z "$room" ] && [ -n "${SP2_CLOUD:-}" ] && [ -z "${SP2_LOCAL:-}" ] && [ -z "${SP2_ON_BOX:-}" ]; then  # opt-in: the warm AWS box (tools/lane-remote.sh)
  fb=$(mktemp "${TMPDIR:-/tmp}/sp2-lane-fb.XXXXXX")
  SP2_FWD_GB=$gb_set bash "$(dirname "$0")/lane-remote.sh" "$fb" "$p" "$@" &  # (a -m given is the job's own figure; else the box measures)
  rp=$!
  # the forwarder stops and cleans up before this one goes (it must not fall back to run the job here)
  trap 'kill $rp 2>/dev/null; wait $rp 2>/dev/null; rm -f "$fb"; exit 143' INT TERM
  wait $rp
  r=$?
  trap - INT TERM
  reason=$(cat "$fb"); rm -f "$fb"
  [ -n "$reason" ] || exit $r  # it ran there (or was killed): its status
  # SP2_CLOUD=1 asked for the box: a job it could not take fails here (69) instead of running on this
  # machine unasked; SP2_ALLOW_LOCAL=1 lets it run in this machine's lane
  case $reason in *timing*|*pinned*|*golden*|*"test suite"*|*"pytest on a directory"*|*"not a git checkout"*) SP2_ALLOW_LOCAL=1 ;; esac  # local by design
  if [ -z "${SP2_ALLOW_LOCAL:-}" ]; then
    echo "lane: the cloud could not take it ($reason); not running it on oscar (SP2_ALLOW_LOCAL=1 to)" >&2
    exit 69
  fi
fi
c=1  # slots a process takes
if [ -n "${SP2_LANE_MEMGB:-}" ]; then
  c=$(awk -v g="$gb" -v w="$(( (N + 2 * $(plat_ncpu) - 1) / (2 * $(plat_ncpu)) ))" 'BEGIN { x = 2 * g; k = (x == int(x)) ? x : int(x) + 1; print (k < w) ? w : k }')
  n=$((p * c))
elif [ -n "${SP2_LANE_CPU:-}" ]; then n=$p  # a slot a process
else n=$(awk -v p="$p" -v g="$gb" 'BEGIN { x = 2 * p * g; printf "%d", (x == int(x)) ? x : int(x) + 1 }'); fi
# A job wider than the lane runs with the processes that fit (at least 1; one process larger than the
# lane takes all of it), SP2_WORKERS the clamped count: the job's own parallelism follows it
# (SP2_LANE_GRANT: space/cores.py workers() takes the count as granted, not the cores idle at the start).
if [ "$n" -gt "$N" ]; then
  was=$p
  if [ -n "${SP2_LANE_MEMGB:-}" ]; then p=$((N / c)); [ "$p" -ge 1 ] || p=1; n=$((p * c)); [ "$n" -le "$N" ] || n=$N
  elif [ -n "${SP2_LANE_CPU:-}" ]; then p=$N; n=$N
  else
    p=$(awk -v n="$N" -v g="$gb" 'BEGIN { x = int(n / (2 * g)); print (x < 1) ? 1 : x }')
    n=$(awk -v p="$p" -v g="$gb" 'BEGIN { x = 2 * p * g; printf "%d", (x == int(x)) ? x : int(x) + 1 }')
    [ "$n" -le "$N" ] || n=$N
  fi
  echo "lane: $was processes × $gb GB do not fit the lane ($N slots): running with $p" >&2
fi
[ "$n" -ge 1 ] || usage
case "$*" in *host.perf* | *perfmodes* | *perfsplit* | *timeline*)  # a niced job sits on the efficiency cores: 2× the µs/step
  echo "lane: hint: this looks like a timing measurement; use 'sh tools/rtf.sh <cmd>' (exclusive, not niced, waits for a quiet machine)" >&2 ;;
esac
floor=${SP2_LANE_FLOOR_GB:-2}
admit_lock() {  # the scan through job_add is one critical section: two waiters that each fit alone must not both pass (plat_swapping sleeps ~1 s between a scan and the admission); fd 7, flock(2) by perl as in tools/cloud-ship.sh (lockf(1) cannot wrap shell functions), gone with the process; not on the AWS box (slot locks only)
  [ -n "$memacc" ] || return 0
  exec 7>"$dir/admit.lock"
  perl -e 'open F, "<&=7"; use Fcntl ":flock"; my $t = shift; alarm($t < 1 ? 1 : $t); exit(flock(F, LOCK_EX) ? 0 : 1)' "${SP2_LANE_ADMIT_S:-5}" || { exec 7>&-; return 1; }
}
admit_unlock() { [ -z "$memacc" ] || exec 7>&-; }  # (nothing started while it is held may outlive it: the job and the daemons start after)
memok() {  # the real-memory gate: available less what the running jobs have yet to take (unreal) and this job's n/2 GB stays at or above the floor (sets avail); not on the AWS box (its lane counts its own)
  [ -z "${SP2_LANE_CPU:-}" ] && [ -z "${SP2_LANE_MEMGB:-}" ] || return 0
  avail=$(plat_availgb) swapping=$(plat_swapping)
  [ "$swapping" = 0 ] && awk -v a="$avail" -v u="$unreal" -v n="$n" -v f="$floor" 'BEGIN { exit !(a - u - n / 2 >= f) }'
}
[ -z "$room" ] || { [ -n "$memacc" ] || usage; room_report; exit 0; }  # (the AWS box's lane counts its own RAM: no verdict from here)

# The job as lockf runs it: its own exit status 75 (lockf's "held") becomes 1.
# Under tools/stages.py (a log, a status file, a heartbeat, a stall watchdog and the machine's job registry: `uv run python tools/stages.py ps`); SP2_NO_STAGES=1 runs it bare.
# A lane.sh with no stages.py beside it (a copy: the box's ~/lane.sh, the lane tests' temp tools) runs bare too, not exit 2.
[ -n "${SP2_NO_STAGES:-}" ] || [ ! -f "$(dirname "$0")/stages.py" ] || set -- uv run --no-project python "$(cd "$(dirname "$0")" && pwd)/stages.py" exec -- "$@"
set -- nice -n "$([ "$(plat_machine)" = oscar ] && echo 19 || echo 10)" env SP2_WORKERS="$p" SP2_LANE_GRANT=1 sh -c '"$@"; r=$?; [ $r -ne 75 ] || r=1; exit $r' lane "$@"
t0=$(date +%s)
me="$dir/queue/$((${SP2_LANE_PRIO:-1} * 10000000000 + t0))-$$-$n"
trap 'rm -f "$me"; [ -z "$memacc" ] || job_del' EXIT
trap 'exit 130' INT TERM
said= said_mem= never0= nv_said=
adm_since= adm_said=0  # X25: a contended admit lock says so (who holds it), after SP2_LANE_CONTENDED_S (60) s, then every SP2_LANE_CONTENDED_EVERY_S (300) s
admit_contended() {  # the silent retries were the blind spot: the holders are named here, as tools/felix-state.sh names them
  now=$(date +%s)
  [ -n "$adm_since" ] || adm_since=$now
  [ $((now - adm_since)) -ge "${SP2_LANE_CONTENDED_S:-60}" ] && [ $((now - adm_said)) -ge "${SP2_LANE_CONTENDED_EVERY_S:-300}" ] || return 0
  holders=$(lsof "$dir/admit.lock" 2>/dev/null | tail -n +2 | awk '{print $1 "(" $2 ")"}' | tr '\n' ' ')
  echo "lane: the admit lock has been contended for $((now - adm_since)) s; holders: ${holders:-none} (sh tools/felix-state.sh: the queue)" >&2
  adm_said=$now
}
while :; do
  : >"$me"
  fit=0
  if admit_lock; then  # a waiter that cannot get the lock in SP2_LANE_ADMIT_S tries again next round
    adm_since=
    scan
    [ -z "$memacc" ] || never_gate  # a request that no ending of lane jobs could admit does not wait forever: exit 76 (tools/lane-mem.sh)
    if [ "$spare" -ge $((n + $(ahead))) ]; then
      if memok; then fit=1
      elif [ -z "$said_mem" ]; then
        if [ "$swapping" = 1 ]; then echo "lane: waiting for memory: the machine is paging (tools/plat.sh plat_swapping)" >&2
        else echo "lane: waiting for memory: $n slots ($(awk -v n="$n" 'BEGIN { print n / 2 }') GB) with $avail GB available would leave under the $floor GB floor (SP2_LANE_FLOOR_GB), counting the $unreal GB the running jobs have yet to take (tools/lane-mem.sh)" >&2; fi
        said_mem=1 mem0=$(date +%s)
      elif [ "$said_mem" = 1 ] && [ $(($(date +%s) - mem0)) -ge "${SP2_LANE_MEMHINT_S:-300}" ]; then  # 2026-10-23: two jobs sat 24 min on a guessed -m
        echo "lane: still waiting for memory after $(($(date +%s) - mem0)) s ($n slots = $(awk -v n="$n" 'BEGIN { print n / 2 }') GB asked, $avail GB available, floor $floor GB): if -m is a guess, measure a process (/usr/bin/time -l: maximum resident set size) and resubmit with it" >&2
        said_mem=2
      fi
    elif [ -z "$said" ]; then
      echo "lane: waiting for $n of $N slots ($p × $gb GB; $spare free$([ "$over" -eq 0 ] || echo ", counting $over slots the running jobs hold beyond what they declared"))" >&2
      said=1
    fi
    if [ $fit -eq 1 ]; then  # registered before it leaves the queue (no round in which it is neither), inside the critical section
      [ -z "$memacc" ] || job_add "$n"  # the lane counts what it holds
      rm -f "$me"  # running: no longer in the way of the queue
    fi
    admit_unlock
  else
    admit_contended
  fi
  if [ $fit -eq 1 ]; then
    pick=$(echo $free | cut -d ' ' -f "1-$n")
    echo "lane: $n of $N slots ($p × $gb GB) after $(($(date +%s) - t0)) s" >&2
    [ -z "$memacc" ] || memguard_up  # the watchdog watches it
    guard_up
    # Each slot one lockf around the next, the highest first (one order for every job: no cycle). Up to
    # 1 s for each: a waiter's or the guard's probe holds a slot for a few ms (with -t 0 it failed 2 of
    # 3 admissions in a busy lane); a slot taken since the scan is 75: scan again.
    (for s in $pick; do set -- lockf -k -s -t 1 "$dir/$s.lock" "$@"; done; exec "$@")
    r=$?
    [ $r -eq 75 ] || exit $r
    [ -z "$memacc" ] || job_del  # a slot taken since the scan: not running yet
  fi
  guard_up
  sleep 2
done
