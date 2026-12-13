#!/bin/sh
# sh tools/lane.sh [-m GB] <n> <command …>: a heavy job (npm run space, a sim, a diagnostic, a suite) on this Mac, queued in jobdesk
# (~/project/max-physical-lab/jobdesk): each Mac's one queue. It admits by CPU and memory, stops the newest job's tree when memory runs
# out and continues it later, records what each job held, and shows everything in `jobdesk board`. n = the processes the job runs that
# load the sim stack (exported as its SP2_WORKERS, space/cores.py; pytest -n 2 is 2), GB = what each holds at its peak: -m, else
# SP2_LANE_GB, else by the caller's checkout ($PWD): 1 if its HEAD has plant/visual.py, else 3 (an older branch, or not a checkout).
# EVERY process that loads the sim stack goes through here, single-file pytest included. The job behaves as a child of the caller: its
# output streams, its exit code comes back, and it stops when the caller is stopped. SP2_LANE_PRIO (default 1): a lower number goes first.
# A compound command goes in sh -c '…'.
#
# Local only: `sh tools/run.sh` (same arguments) puts the job on whichever Mac has room, asking `lane.sh --room [-m GB] <n>` (one line,
# "room <fit> <GB short> <n> <GB>": fit 1 would start now, 0 would wait, 2 can never run here; nothing started).
# SP2_LOCAL=1 marks a timing measurement (space.bench, pytest -m timing): another CPU would make the number meaningless.
# Exit 76: it can never fit this Mac; 77: under SP2_LANE_DISK_FLOOR_GB (10) free on $HOME's volume (#349); 78: no project python or no
# jobdesk. On Linux without jobdesk (a CI or cloud box that runs one job) the command runs directly.
#
#   sh tools/lane.sh 2 npm run space
#   sh tools/lane.sh -m 2 1 uv run python a big script   # a process known to hold 2 GB
set -u
# A worktree's copy of this script is whatever its branch was cut with (2026-10-20: stale copies ran beside the fixed one). Hand over to
# the main checkout's copy when that differs from this one; the caller's $PWD, and with it the checkout detection, stay the caller's.
# SP2_LANE_MAIN is set by the hand-over itself (no loop) and by the lane's own tests, which run this very file.
_main=$HOME/project/max-physical-lab/stewart-platform-2-0/tools
if [ -z "${SP2_LANE_MAIN:-}" ]; then
  for _f in lane.sh plat.sh lane-lib.sh; do
    if [ -f "$_main/$_f" ] && ! cmp -s "$_main/$_f" "$(dirname "$0")/$_f"; then
      # said, never silent (issue #314): the run executes the main checkout's lane, not the one this worktree shows
      echo "lane: $_f differs from the main checkout's; running $_main/lane.sh (fast-forward the main checkout to run this one)" >&2
      SP2_LANE_MAIN=1 exec sh "$_main/lane.sh" "$@"
    fi
  done
fi
. "$(dirname "$0")/plat.sh"
. "$(dirname "$0")/lane-lib.sh"  # lane_mark: what tools/lanewatch.sh finds a lane job by
usage() { echo "usage: sh tools/lane.sh [-m GB] <processes ≥ 1> <command …>  (a && b: sh -c 'a && b')" >&2; exit 2; }
jd=${SP2_JOBDESK:-$HOME/.local/bin/jobdesk}
room=; [ "${1:-}" != --room ] || { room=1; shift; }

if [ -n "${SP2_LANE_GB:-}" ]; then
  gb=$SP2_LANE_GB
elif git -C "$PWD" cat-file -e HEAD:plant/visual.py 2>/dev/null; then
  gb=1  # the caller's checkout has the plant without the visual meshes
else
  gb=3  # a branch from before 3d3dc1f, or not a checkout: 2.5 GB a process
fi
if [ "${1:-}" = -m ]; then [ $# -ge 2 ] || usage; gb=$2; shift 2; fi
case $gb in '' | *[!0-9.]* | .*) usage ;; esac
case ${1:-} in '' | *[!0-9]* | 0*) usage ;; esac
p=$1; shift
req_p=$p  # (as requested: the clamp below may run fewer, and a resume reruns the request)
[ $# -gt 0 ] || [ -n "$room" ] || usage
case ${1:-} in -*) usage ;; esac  # -m goes before the process count; after it, it would be read as the command
slots() { awk -v p="$1" -v g="$gb" 'BEGIN { x = 2 * p * g; printf "%d", (x == int(x)) ? x : int(x) + 1 }'; }  # half-GB units, rounded up
total() { awk -v p="$p" -v g="$gb" -v m="$1" 'BEGIN { t = p * g; printf "%g", (t > m) ? m : t }'; }  # GB of the whole job, at most m
fit_processes() { awk -v m="$1" -v g="$gb" 'BEGIN { x = int(m / g); print (x < 1) ? 1 : x }'; }  # processes of GB each in m GB

if [ -n "$room" ]; then
  [ -x "$jd" ] || { echo "lane: no jobdesk at $jd" >&2; exit 78; }
  set -- $("$jd" fit -c "$p" -m "$(total 1000000)")
  [ $# -eq 2 ] || { echo "lane: jobdesk fit gave no answer" >&2; exit 1; }
  echo "room $1 $2 $p $gb"
  exit 0
fi

# The libraries size their thread pools by the machine's cores, not the job's: each is told the job's count (user 2026-12-13).
thread_env() { echo "NUMBA_NUM_THREADS=$1 OMP_NUM_THREADS=$1 OPENBLAS_NUM_THREADS=$1 VECLIB_MAXIMUM_THREADS=$1 MKL_NUM_THREADS=$1"; }

# Inside a lane job (SP2_LANE_HELD: the half-GB units its job holds), a lane.sh runs in that grant: no second admission, which would
# wait for the outer job's own memory to come free (11-30: test:changed under a lane job waited 35 min beside its parent).
held=${SP2_LANE_HELD:-}
if [ -n "$held" ]; then
  # the job's cores bound it too (SP2_WORKERS, set by what admitted the job): asking for more raises nothing (#877: `lane.sh 4` in a 2-core job)
  case ${SP2_WORKERS:-} in '' | *[!0-9]* | 0*) ;; *) [ "$p" -le "$SP2_WORKERS" ] || p=$SP2_WORKERS ;; esac
  if [ "$(slots "$p")" -gt "$held" ]; then p=$(fit_processes "$(awk -v h="$held" 'BEGIN { print h / 2 }')"); fi
  n=$(slots "$p"); [ "$n" -le "$held" ] || n=$held
  echo "lane: inside a lane job's grant ($held half-GB): $p × $gb GB here, no second admission" >&2
  exec env $(thread_env "$p") SP2_WORKERS="$p" SP2_LANE_GRANT=1 SP2_LANE_HELD="$n" "$@"
fi
case "$*" in *space.bench* | *"pytest -m timing"*)  # a niced job sits on the efficiency cores: 2× the µs/step
  echo "lane: hint: this looks like a timing measurement; use 'sh tools/rtf.sh <cmd>' (exclusive, not niced, waits for a quiet machine)" >&2 ;;
esac
disk=$(plat_diskgb "$HOME")  # a job that fills the disk dies writing (ENOSPC lost a test:changed job on felix, 12-05, #349): refused before it starts
if [ -n "$disk" ] && [ "$disk" -lt "${SP2_LANE_DISK_FLOOR_GB:-10}" ]; then
  echo "lane: refused (exit 77, disk): $disk GB free on the volume of $HOME, under the ${SP2_LANE_DISK_FLOOR_GB:-10} GB floor (SP2_LANE_DISK_FLOOR_GB); free space first (old deploys: deploy/prune-deploys.sh; venvs: tools/felix-venv.sh gc; compiled models: uv run python -m plant.mjb gc; link records: deploy/backup.sh)" >&2
  exit 77
fi
known="$*"  # the command as asked: jobdesk keys its history by it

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
if [ ! -x "$jd" ]; then
  [ "$(plat_os)" = linux ] || {
    echo "lane: refused (exit 78, no jobdesk): $jd is missing; install it: sh ~/project/max-physical-lab/jobdesk/deploy/install.sh" >&2
    exit 78
  }
  exec env $(thread_env "$p") SP2_WORKERS="$p" SP2_LANE_GRANT=1 SP2_LANE_HELD="$(slots "$p")" SP2_LANE_REQUEST="$gb $req_p" "$@"
fi
most=$("$jd" room | sed -n 's/.*"max": *\([0-9.]*\).*/\1/p')
[ -n "$most" ] || { echo "lane: jobdesk room gave no answer" >&2; exit 1; }
# A job larger than the Mac runs with the processes that fit (at least 1; one process larger than it takes all of it), SP2_WORKERS the
# clamped count: the job's own parallelism follows it (SP2_LANE_GRANT: space/cores.py workers() takes the count as granted).
if awk -v p="$p" -v g="$gb" -v m="$most" 'BEGIN { exit !(p * g > m) }'; then
  was=$p
  p=$(fit_processes "$most")
  echo "lane: $was processes × $gb GB do not fit this Mac ($most GB): running with $p" >&2
fi
# The job's own shell carries lane_mark as its $0, so lanewatch finds it and all it starts.
set -- env SP2_LANE_REQUEST="$gb $req_p" sh -c '"$@"; exit $?' "$lane_mark" "$@"
[ "$(plat_machine)" != oscar ] || set -- nice -n 9 "$@"  # the laptop in use: below jobdesk's own niceness
exec "$jd" exec -c "$p" -m "$(total "$most")" --prio $((1 - ${SP2_LANE_PRIO:-1})) --as="$known" -- "$@"
