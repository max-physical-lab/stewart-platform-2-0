#!/bin/sh
# sh tools/lane.sh [-m GB] <n> <command …>: a heavy job (npm run space, a sim,
# a diagnostic, a suite) on this machine, in the lane: n = the processes it
# runs that load the sim stack (exported as its SP2_WORKERS, space/cores.py;
# pytest -n 2 is 2), GB = what each holds at its peak: -m, else SP2_LANE_GB,
# else by the caller's checkout ($PWD): 1 if its HEAD has plant/visual.py,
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
# the numbers and the largest -m / n that fits (tools/lane-mem.sh never_gate). Under SP2_LANE_DISK_FLOOR_GB (10) free on $HOME's volume, a job is
# refused at once (exit 77, #349): one that fills the disk dies writing and is lost. What a RUNNING job holds is measured, not
# taken from its -m (2026-10-24: 4 jobs declared 2.5 GB, held 3.3 GB, all admitted, oscar at load 128 / 8.9 GB swap):
# tools/lane-mem.sh charges max(declared, RSS of its process tree), a young job its declared size plus a ramp
# allowance, and `--memguard`, a watchdog started beside each lane, SIGSTOPs the newest job's tree when the machine
# runs out of memory or pages and SIGCONTs it when there is room (docs/compute.md). A sim process held
# 2.1–2.6 GB until the plant and the host's dynamics dropped the visual
# meshes (plant/visual.py, host/rules/dynamics.py: Plant('golf') 941 → 108 MB);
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
# Local by default (user, 2026-10-23: oscar and felix are full lanes, memory-gated; felix's through
# tools/felix-run.sh). This script only ever queues HERE: `sh tools/run.sh` (same arguments) puts the job on whichever Mac has room, asking
# `lane.sh --room [-m GB] <n>` (one line: would it be admitted now, else how many GB short; nothing started).
# SP2_LOCAL=1 marks a timing measurement (space.bench, pytest -m timing): another CPU would make the number meaningless.
#
#   sh tools/lane.sh 2 npm run space
#   sh tools/lane.sh 1 uv run python a diag script
#   sh tools/lane.sh -m 2 1 uv run python a big script   # a process known to hold 2 GB
set -u
# A worktree's copy of this script is whatever its branch was cut with: 2026-10-20 sessions in old worktrees ran
# their stale lane.sh (old forward, no upload lock) beside the fixed one. Hand over to the main checkout's copy
# when that differs from this one. The caller's $PWD, and with it the
# checkout detection and the forwarded tree, stay the caller's.
# SP2_LANE_MAIN is set by the hand-over itself (no loop) and by the lane's own tests, which run this very file.
_main=$HOME/project/max-physical-lab/stewart-platform-2-0/tools
if [ -z "${SP2_LANE_MAIN:-}" ]; then  # (lane.sh, and the files it sources: any of them differing hands over)
  for _f in lane.sh lane-mem.sh plat.sh lane-lib.sh lockf.sh; do
    if [ -f "$_main/$_f" ] && ! cmp -s "$_main/$_f" "$(dirname "$0")/$_f"; then
      # said, never silent (issue #314): the run executes the main checkout's lane, not the one this worktree shows
      echo "lane: $_f differs from the main checkout's; running $_main/lane.sh (fast-forward the main checkout to run this one)" >&2
      SP2_LANE_MAIN=1 exec sh "$_main/lane.sh" "$@"
    fi
  done
fi
. "$(dirname "$0")/plat.sh"  # ncpu, memgb: one spelling on Darwin and Linux
lockf_cmd=$(plat_lockf_cmd "$(dirname "$0")")  # the lockf command word (the slot chain and lane-lib's probe run it)
. "$(dirname "$0")/lane-lib.sh"  # lane_slot_free: the one per-slot probe (where.sh uses it too)
usage() { echo "usage: sh tools/lane.sh [-m GB] <processes ≥ 1> <command …>  (a && b: sh -c 'a && b')" >&2; exit 2; }
[ -n "${SP2_LANE_SLOTS:-}" ] || SP2_LANE_SLOTS=$(plat_laneslots)
# SP2_LANE_CAP, when set, caps the slots here (an exported SP2_LANE_SLOTS too; the lane's own tests).
if [ -n "${SP2_LANE_CAP:-}" ] && [ "$SP2_LANE_SLOTS" -gt "$SP2_LANE_CAP" ]; then
  SP2_LANE_SLOTS=$SP2_LANE_CAP
fi
N=$SP2_LANE_SLOTS
dir=${SP2_LANE_DIR:-/tmp/sp2-lane-gb}
mkdir -p "$dir/queue"
me=
over=0 reg=0 pend=0 unreal=0 charged=0 acct_ok=1
. "$(dirname "$0")/lane-mem.sh"  # what the running jobs hold, and the watchdog

held() {  # held <lock>: by a job, not by another waiter's probe (two tries 0.2 s apart)
  ! lane_slot_free "$1" && { sleep 0.2; ! lane_slot_free "$1"; }
}
scan() {  # free, nfree: this lane's free slots; spare: nfree less what the running jobs hold beyond their -m and the slots an admitted job has yet to lock
  free= nfree=0 i=0
  while [ $i -lt "$N" ]; do
    lane_slot_free "$dir/$i.lock" && { free="$free $i"; nfree=$((nfree + 1)); }
    i=$((i + 1))
  done
  # A job is registered (job_add) inside the admit lock but takes its slots after it (the lockf chain): until then its slots read free. Counting
  # only free locks admitted a second waiter in that window, and the two raced for the slot (#83: on Linux the flock shim widens the window).
  # pend = the registered slots no lock holds yet (registered less held, never below 0; a probe's momentary hold only lowers it).
  lane_account; pend=$((reg - (N - nfree))); [ "$pend" -gt 0 ] || pend=0
  spare=$((nfree - over - pend))
}
ahead() {  # the need of the oldest live waiter queued before this one ($me)
  for t in $(ls "$dir/queue" | sort -t- -k1,1n -k2,2n); do
    [ "$dir/queue/$t" != "$me" ] || { echo 0; return; }
    q=${t#*-}
    if kill -0 "${q%-*}" 2>/dev/null; then echo "${t##*-}"; return; fi
    rm -f "$dir/queue/$t"  # its waiter is gone
  done
  echo 0
}
[ "${1:-}" != --memguard ] || { memguard; exit 0; }
# The facts and holds tools/labctl.py reads and drives (one owner each: the lane's own functions). --report: this lane, nothing changed.
# --pause / --resume <pid>: a registered lane job's tree, held by hand: the memguard never resumes a manual pause.
[ "${1:-}" != --report ] || { report; exit 0; }
case ${1:-} in --pause) [ -n "${2:-}" ] || usage; manual_pause "$2"; exit $? ;; --resume) [ -n "${2:-}" ] || usage; manual_resume "$2"; exit $? ;; esac
room=; [ "${1:-}" != --room ] || { room=1; shift; }  # --room [-m GB] <n>: would it be admitted now? One line, nothing started (room_report, tools/lane-mem.sh; tools/run.sh)

if [ -n "${SP2_LANE_GB:-}" ]; then
  gb=$SP2_LANE_GB
elif git -C "$PWD" cat-file -e HEAD:plant/visual.py 2>/dev/null; then
  gb=1  # the caller's checkout has the plant without the visual meshes
else
  gb=3  # a branch from before 3d3dc1f, or not a checkout: 2.5 GB a process
fi
gb_set=${SP2_LANE_GB:-}
if [ "${1:-}" = -m ]; then [ $# -ge 2 ] || usage; gb=$2 gb_set=$2; shift 2; fi
case $gb in '' | *[!0-9.]* | .*) usage ;; esac
case ${1:-} in '' | *[!0-9]* | 0*) usage ;; esac
p=$1; shift
req_p=$p  # (as requested: the clamp below may run fewer, and a resume reruns the request)
[ $# -gt 0 ] || [ -n "$room" ] || usage
n=$(awk -v p="$p" -v g="$gb" 'BEGIN { x = 2 * p * g; printf "%d", (x == int(x)) ? x : int(x) + 1 }')  # half-GB slots
# A job wider than the lane runs with the processes that fit (at least 1; one process larger than the
# lane takes all of it), SP2_WORKERS the clamped count: the job's own parallelism follows it
# (SP2_LANE_GRANT: space/cores.py workers() takes the count as granted, not the cores idle at the start).
# Inside a lane job (SP2_LANE_HELD: the slots its lane granted it), a lane.sh runs in that grant: no second admission, which would wait for
# the outer job's own slots and memory to come free (11-30: test:changed under a lane job waited 35 min for 12 slots beside its parent's 8).
held=${SP2_LANE_HELD:-}
[ -z "$held" ] || [ -n "$room" ] || N=$held
if [ "$n" -gt "$N" ]; then
  was=$p
  p=$(awk -v n="$N" -v g="$gb" 'BEGIN { x = int(n / (2 * g)); print (x < 1) ? 1 : x }')
  n=$(awk -v p="$p" -v g="$gb" 'BEGIN { x = 2 * p * g; printf "%d", (x == int(x)) ? x : int(x) + 1 }')
  [ "$n" -le "$N" ] || n=$N
  echo "lane: $was processes × $gb GB do not fit the lane ($N slots): running with $p" >&2
fi
[ "$n" -ge 1 ] || usage
if [ -n "$held" ] && [ -z "$room" ]; then  # (the clamp above fitted it to the grant: SP2_WORKERS the processes that fit)
  echo "lane: inside a lane job's grant ($held slots): $p × $gb GB here, no second admission" >&2
  exec env SP2_WORKERS="$p" SP2_LANE_GRANT=1 SP2_LANE_HELD="$n" "$@"
fi
case "$*" in *space.bench* | *"pytest -m timing"*)  # a niced job sits on the efficiency cores: 2× the µs/step
  echo "lane: hint: this looks like a timing measurement; use 'sh tools/rtf.sh <cmd>' (exclusive, not niced, waits for a quiet machine)" >&2 ;;
esac
floor=${SP2_LANE_FLOOR_GB:-2}
disk=$(plat_diskgb "$HOME")  # a job that fills the disk dies writing (ENOSPC lost a test:changed job on felix, 12-05, #349): refused before it starts
if [ -n "$disk" ] && [ "$disk" -lt "${SP2_LANE_DISK_FLOOR_GB:-10}" ]; then
  echo "lane: refused (exit 77, disk): $disk GB free on the volume of $HOME, under the ${SP2_LANE_DISK_FLOOR_GB:-10} GB floor (SP2_LANE_DISK_FLOOR_GB); free space first (old deploys: deploy/prune-deploys.sh; venvs: tools/felix-venv.sh gc; compiled models: uv run python -m plant.mjb gc; link records: deploy/backup.sh)" >&2
  exit 77
fi
admit_lock() {  # the scan through job_add is one critical section: two waiters that each fit alone must not both pass (plat_swapping sleeps ~1 s between a scan and the admission); fd 7, flock(2) by perl (lockf(1) cannot wrap shell functions), gone with the process
  exec 7>"$dir/admit.lock"
  perl -e 'open F, "<&=7"; use Fcntl ":flock"; my $t = shift; alarm($t < 1 ? 1 : $t); exit(flock(F, LOCK_EX) ? 0 : 1)' "${SP2_LANE_ADMIT_S:-5}" || { exec 7>&-; return 1; }
}
admit_unlock() { exec 7>&-; }  # (nothing started while it is held may outlive it: the job and the daemons start after)
memok() {  # the real-memory gate: available less what the running jobs have yet to take (unreal) and this job's n/2 GB stays at or above the floor (sets avail)
  avail=$(plat_availgb) swapping=$(plat_swapping)
  [ "$swapping" = 0 ] && awk -v a="$avail" -v u="$unreal" -v n="$n" -v f="$floor" 'BEGIN { exit !(a - u - n / 2 >= f) }'
}
[ -z "$room" ] || { room_report; exit 0; }

# The job as lockf runs it: its own exit status 75 (lockf's "held") becomes 1.
# Under tools/stages.py (a log, a status file, a heartbeat, a stall watchdog and the machine's job registry: `uv run python tools/stages.py ps`); SP2_NO_STAGES=1 runs it bare.
# A lane.sh with no stages.py beside it (a copy: the lane tests' temp tools) runs bare too, not exit 2.
# stages.py imports hw-console (hwc.ops via core/), so it runs in the project's own python (UV_PROJECT_ENVIRONMENT, else the checkout's .venv: no uv
# start), never a bare `uv run --no-project` one. A python that is missing or cannot import hwc.ops (a venv from before the pin) is refused
# here with the remedy (exit 78, before the job queues): running the job bare would drop its stages record without a word. SP2_NO_STAGES=1 is the explicit way out.
stages=$(cd "$(dirname "$0")" && pwd)/stages.py
venvpy="${UV_PROJECT_ENVIRONMENT:-$(dirname "$stages")/../.venv}/bin/python"
if [ -z "${SP2_NO_STAGES:-}" ] && [ -f "$stages" ]; then
  "$venvpy" -c 'import hwc.ops' 2>/dev/null || {
    echo "lane: refused (exit 78, no project python): $venvpy is missing or cannot import hw-console (hwc.ops); run \`uv sync\` in this checkout, or SP2_NO_STAGES=1 to run without the stages record" >&2
    exit 78
  }
  set -- "$venvpy" "$stages" exec -- "$@"
fi
# The request as the waiter's ticket holds it (cwd, GB, processes as asked, then the command's words one per line): tools/labctl.py move resubmits it.
req_text=$(printf '%s\n' "$PWD" "$gb" "$req_p" "$@")
set -- nice -n "$([ "$(plat_machine)" = oscar ] && echo 19 || echo 10)" env SP2_WORKERS="$p" SP2_LANE_GRANT=1 SP2_LANE_HELD="$n" SP2_LANE_REQUEST="$gb $req_p" sh -c '"$@"; r=$?; [ $r -ne 75 ] || r=1; exit $r' lane "$@"
t0=$(date +%s)
me="$dir/queue/$((${SP2_LANE_PRIO:-1} * 10000000000 + t0))-$$-$n"
trap 'rm -f "$me"; job_del' EXIT
trap 'exit 130' INT TERM
said= said_mem= never0= nv_said= ps_said= ps0=
adm_since= adm_said=0  # A contended admit lock says so (who holds it), after SP2_LANE_CONTENDED_S (60) s, then every SP2_LANE_CONTENDED_EVERY_S (300) s
admit_contended() {  # the silent retries were the blind spot: the holders are named here, as tools/felix-state.sh names them
  now=$(date +%s)
  [ -n "$adm_since" ] || adm_since=$now
  [ $((now - adm_since)) -ge "${SP2_LANE_CONTENDED_S:-60}" ] && [ $((now - adm_said)) -ge "${SP2_LANE_CONTENDED_EVERY_S:-300}" ] || return 0
  holders=$(lsof "$dir/admit.lock" 2>/dev/null | tail -n +2 | awk '{print $1 "(" $2 ")"}' | tr '\n' ' ')
  echo "lane: the admit lock has been contended for $((now - adm_since)) s; holders: ${holders:-none} (sh tools/felix-state.sh: the queue)" >&2
  adm_said=$now
}
printf '%s\n' "$req_text" >"$me"  # the ticket: written once here, then only inside the admit lock (below)
while :; do
  fit=0
  if admit_lock; then  # a waiter that cannot get the lock in SP2_LANE_ADMIT_S tries again next round
    # A `prio` move renames the ticket and labctl's withdraw removes it, both under this same lock: so the name is read and, if it is gone,
    # written again only here. A write outside the lock could recreate a name a rename had just retired (a ghost ticket).
    _mine=$(ls "$dir/queue" 2>/dev/null | grep -- "-$$-$n\$" | head -n 1)
    if [ -n "$_mine" ]; then me="$dir/queue/$_mine"; touch -c "$me"  # a round's heartbeat (-c: never recreates a withdrawn ticket)
    else printf '%s\n' "$req_text" >"$me"; fi
    adm_since=
    scan
    never_gate  # a request that no ending of lane jobs could admit does not wait forever: exit 76 (tools/lane-mem.sh)
    [ "$acct_ok" = 0 ] || ps0=  # (a failed read's wait is counted from its first failure: SP2_LANE_PS_WAIT_S)
    if [ "$acct_ok" = 0 ]; then  # the running jobs cannot be counted (ps failed): no admission, retried every round, but not for ever
      _now=$(date +%s); [ -n "$ps0" ] || ps0=$_now
      _pids=$(registered_pids)
      if [ $((_now - ps0)) -ge "${SP2_LANE_PS_WAIT_S:-60}" ]; then
        admit_unlock
        echo "lane: refused (exit 75, busy): the process list has been unreadable (ps failed) for $((_now - ps0)) s, so the lane's running jobs (pids: ${_pids:-none}) cannot be counted and nothing is admitted blind (SP2_LANE_PS_WAIT_S)" >&2
        exit 75
      fi
      if [ -z "$ps_said" ] || [ $((_now - ps_said)) -ge 60 ]; then  # said once, then again every minute
        echo "lane: waiting: the process list cannot be read (ps failed), so the running jobs cannot be counted (pids: ${_pids:-none}); refused (exit 75) in $((ps0 + ${SP2_LANE_PS_WAIT_S:-60} - _now)) s unless ps reads again" >&2
        ps_said=$_now
      fi
    elif [ "$spare" -ge $((n + $(ahead))) ]; then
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
      q=$(uv run python "$(dirname "$0")/estimate.py" queue --dir "$dir" 2>/dev/null) && [ -n "$q" ] && echo "lane: $q" >&2  # the wait, from the holders' typical run (tools/estimate.py; best effort)
      said=1
    fi
    if [ $fit -eq 1 ]; then  # registered before it leaves the queue (no round in which it is neither), inside the critical section
      job_add "$n"  # the lane counts what it holds
      rm -f "$me"  # running: no longer in the way of the queue
    fi
    admit_unlock
  else
    admit_contended
  fi
  if [ $fit -eq 1 ]; then
    pick=$(echo $free | cut -d ' ' -f "1-$n")
    echo "lane: $n of $N slots ($p × $gb GB) after $(($(date +%s) - t0)) s" >&2
    memguard_up  # the watchdog watches it
    # Each slot one lockf around the next, the highest first (one order for every job: no cycle). Up to
    # 1 s for each: a waiter's probe holds a slot for a few ms (with -t 0 it failed 2 of
    # 3 admissions in a busy lane); a slot taken since the scan is 75: scan again.
    (for s in $pick; do set -- $lockf_cmd -k -s -t 1 "$dir/$s.lock" "$@"; done; exec "$@")
    r=$?
    [ $r -eq 75 ] || exit $r
    job_del  # a slot taken since the scan: not running yet
  fi
  sleep 2
done
