#!/bin/bash
# tools/lane.sh's forwarder: the heavy job goes to the warm AWS box (tools/cloud-up.sh)
# instead of running on this Mac. Not called by hand:
#   lane-remote.sh --check                       exit 0 when the warm box is up (30 s cache)
#   lane-remote.sh --available                   exit 0 when a job may go to the cloud; 2: no key; 3: the day's budget is spent (test-changed uses it)
#   lane-remote.sh <fallback file> <p> <cmd …>   forward; the exit status is the job's. Anything but
#                                                a forwarded run leaves a reason in <fallback file>: lane.sh runs it here.
#
# Runs here, never forwarded: SP2_LOCAL=1 (an RTF / timing measurement sets it: the box is another
# CPU), the commands that are timing or serve (host.perf, timeline, space.bench, host.server), pytest
# that may run timing tests (RTF or wall time: only oscar measures them): `-m timing`, a named file (`::node ids`
# stripped) with `mark.timing`, a directory or no file at all unless the marker expression says `not timing`,
# `npm test` and its kin.
#
# Detection ($SP2_CLOUD_STATE, default ~/.cache/sp2-cloud; tools/cloud-state.sh): `lane` (cloud-up
# writes "<id> <ip>"; else one `aws describe-instances` finds the box and writes it), `alive` (its
# mtime, ≤ 30 s: no check), else one ssh (3 s); a failed one opens the door for this IP and tries again,
# then asks AWS whether the box is gone (`down`, 30 s: no more tries; the ledger line closes). A box that
# exists but does not answer yet (boot.lock held: someone is booting it; or younger than 3 min) is waited
# for (up to 10 min), not bypassed.
#
# Forwarding: the caller's checkout as @work (HEAD + the working tree, untracked included; a git bundle
# of what the box lacks; the build products through S3 when their hash is new: tools/cloud-ship.sh,
# tools/cloud-s3.sh) into a worktree on the box. The job is DETACHED (tools/cloud-job.sh, tools/cloud-follow.sh):
# the box runs the command in the caller's relative cwd inside the lane (~/lane.sh: a slot a vCPU) as a systemd
# unit, logging to a file it also syncs to s3://<bucket>/jobs/<id>/, and publishes the results there when it ends;
# this side follows the log over short ssh calls (the S3 copy when ssh is down), then fetches every file the job
# wrote from S3 (ssh tar as the fallback) to the same paths (not over a file changed here since the ship: that
# copy goes to design/out/cloud/<ref>/). A dropped or slow link only delays; it never stops the job.
# Every slow step runs in the background and is waited for: a TERM interrupts it now.
#   - nothing was started on the box (boot, ship, the job never began; the box is unreachable): the job runs here.
#   - the submit's answer was lost: the box says whether the job started; a started one is followed, never run twice.
#   - SP2_SHIP_LEGACY=1: the old attached protocol (one ssh for the job's life) and the tar over ssh for assets.
#   - copy-back is tried 3 times; failing, the exit is non-zero (the job ran: never again here).
# While the job runs `alive` and the ledger's last-seen are refreshed every minute.
set -u
tool=lane
. "$(dirname "$0")/cloud-lib.sh"
. "$here/cloud-ship.sh"
. "$here/cloud-follow.sh"
export CLOUD_MUX=1
[ -z "${SP2_LANE_TRACE:-}" ] || { PS4='+ ${SECONDS}s ${FUNCNAME:-main}: '; set -x; }  # SP2_LANE_TRACE=1: where a forward's seconds go (stderr)
KEY=$CLOUD_KEY_FILE
parent=$PPID  # lane.sh: when it is gone nobody wants this job (to_local)
tmp= tmpref= jobid= pid= hb= box= lane_epoch=

killtree() {  # killtree <pid>: it and everything under it
  local c
  for c in $(pgrep -P "$1" 2>/dev/null); do killtree "$c"; done
  kill "$1" 2>/dev/null || :
}
bg() {  # bg <cmd …>: in the background and waited for, so a TERM interrupts the wait (a foreground child would defer it)
  local r
  "$@" & pid=$!
  wait $pid; r=$?
  pid=
  return $r
}
abort() {
  trap '' INT TERM
  [ -z "$pid" ] || killtree "$pid"
  exit 130
}
trap abort INT TERM

discover() {  # no state: one AWS call finds a running warm box
  cloud_find_lane || return 1
  [ -n "$lane_id" ] && [ "$lane_ip" != None ] || return 1
  cloud_state_set "$lane_id" "$lane_ip" "$(iso_epoch "$lane_t")"
}
reach() {  # ssh to the box, 3 s; its vCPU count to $CLOUD_STATE/vcpu
  read -r _ ip < "$CLOUD_STATE/lane" || return 1
  CLOUD_MUX= CLOUD_CT=3 ssh_ "ubuntu@$ip" nproc --all > "$CLOUD_STATE/vcpu.new" 2>"$CLOUD_STATE/reach.err" && mv "$CLOUD_STATE/vcpu.new" "$CLOUD_STATE/vcpu"
}
probe() {  # 0: the box answers; 1: there is none; 2: there is one that does not answer (or AWS did not say)
  local tmp
  if [ ! -f "$CLOUD_STATE/lane" ]; then
    discover 2>/dev/null || return 1
  fi
  reach && return 0
  tmp=$(mktemp -d "${TMPDIR:-/tmp}/sp2-lane.XXXXXX")  # this IP may have moved: open the door once more
  cloud_open_door 2>/dev/null; rm -rf "$tmp"
  reach && return 0
  cloud_find_lane 2>/dev/null || return 2  # AWS did not answer: neither "gone" nor "up"
  [ -z "$lane_t" ] || lane_epoch=$(iso_epoch "$lane_t")
  [ -n "$lane_id" ] && return 2
  cloud_state_clear; return 1
}
boot() {  # a job is waiting and there is no box: start one (cloud-up reuses one that is up; one boot at a time)
  echo "lane: no AWS box; booting one for this job (idle stop 5 min)" >&2
  lockf -k "$CLOUD_STATE/boot.lock" bash "$here/cloud-up.sh" --idle-min 5 >&2 || return 1
  [ -f "$CLOUD_STATE/lane" ] && reach
}
booting() {  # a box is on its way: a boot holds boot.lock, and an instance under 3 min old is still bootstrapping
  ! lockf -k -s -t 0 "$CLOUD_STATE/boot.lock" true && return 0
  [ -n "$lane_epoch" ] && [ $(( $(date +%s) - lane_epoch )) -lt 180 ]
}
wait_box() {  # up to 10 min for the box on its way to answer
  local end=$(( $(date +%s) + 600 ))
  echo "lane: the box is booting; waiting for it" >&2
  while [ "$(date +%s)" -lt "$end" ]; do
    reach 2>/dev/null && return 0
    booting || return 1
    sleep "${SP2_LANE_POLL:-5}"
  done
  return 1
}
# box_up [boot]: 0 when a box answers; with `boot`, one is started when there is none, and a box that is
# booting is waited for
box_up() {
  [ -f "$KEY" ] || return 1
  if [ -f "$CLOUD_STATE/lane" ] && [ "$(mtime_age "$CLOUD_STATE/alive")" -lt 30 ]; then return 0; fi
  [ "$(mtime_age "$CLOUD_STATE/down")" -ge 30 ] || return 1  # a failed boot or a box that would not answer: 30 s of local
  probe; r=$?
  if [ $r -eq 1 ] && [ "${1:-}" = boot ]; then boot || { : > "$CLOUD_STATE/down"; return 1; }; r=0; fi
  if [ $r -eq 2 ] && [ "${1:-}" = boot ] && booting && wait_box; then r=0; fi
  [ $r -eq 0 ] || { : > "$CLOUD_STATE/down"; return 1; }
  : > "$CLOUD_STATE/alive"; ledger_seen "$(cut -d' ' -f1 "$CLOUD_STATE/lane")"
}

case ${1:-} in
  --check) box_up; exit ;;  # the box is up now (no boot)
  --available) [ -f "$KEY" ] || exit 2; cloud_budget_ok 2>/dev/null || exit 3; exit 0 ;;  # 0: a job may go to the cloud; 2: no key (no cloud here at all); 3: today's budget is spent
esac
FB=$1 p=$2; shift 2
to_local() {  # to_local <reason> <warn 0|1>
  # lane.sh runs the job here once this exits: not when lane.sh itself was killed meanwhile
  [ "$(ps -o ppid= -p $$ | tr -d ' ')" = "$parent" ] || exit 143
  echo "$1" > "$FB"
  [ "$2" -eq 0 ] || echo "lane: $1; running here" >&2
  exit 0
}
all="$*"
may_pin() {  # 0 (and $why): the command may run tests marked timing (oscar only)
  local a skip=0 nfile=0 ndir=0
  case $all in *"npm test"*|*"npm run test"*|*test:changed*|*test:felix*) why="the test suite"; return 0 ;; esac
  case $all in *pytest*) ;; *) return 1 ;; esac
  if printf '%s' "$all" | sed 's/not  *timing//g' | grep -Eq "(^|[ '\"=(])timing([ '\"):]|\$)"; then why="timing tests"; return 0; fi
  printf '%s' "$all" | grep -Eq 'not  *timing' && skip=1
  set -f
  for a in $all; do
    a=${a//\'/}; a=${a//\"/}; a=${a%%::*}
    case $a in
      *.py) nfile=$((nfile + 1))
        if [ -f "$a" ] && grep -Eq '^[[:space:]]*(@pytest\.mark\.timing|pytestmark.*timing)' "$a"; then set +f; why="timing tests ($a)"; return 0; fi ;;
      -*) ;;
      *) [ ! -d "$a" ] || ndir=$((ndir + 1)) ;;
    esac
  done
  set +f
  if [ $skip -eq 0 ] && { [ $nfile -eq 0 ] || [ $ndir -gt 0 ]; }; then why="pytest on a directory or the whole suite (may include timing tests)"; return 0; fi
  return 1
}
# policy: what runs here
case $all in *host.perf*|*timeline*|*space.bench*|*host.server*|*"npm run serve"*) to_local "timing/serving command" 0 ;; esac
why=; if may_pin; then to_local "$why" 0; fi

tmp=$(mktemp -d "${TMPDIR:-/tmp}/sp2-lane.XXXXXX")
cleanup() {
  trap '' INT TERM
  [ -z "$hb" ] || killtree "$hb"
  [ -z "$jobid" ] || [ -z "$box" ] || ssh_ "$box" "sh -s -- finish $jobid" < "$here/cloud-job.sh" >/dev/null 2>&1 || :
  [ -z "$tmpref" ] || git update-ref -d "$tmpref" 2>/dev/null || :
  rm -rf "$tmp"
}
trap cleanup EXIT
bg box_up boot || to_local "no AWS box" 0

top=$(git rev-parse --show-toplevel 2>/dev/null) || to_local "not a git checkout" 0
rel=$(git rev-parse --show-prefix)
read -r lane_iid ip < "$CLOUD_STATE/lane"
box=ubuntu@$ip

t0=$(date +%s)
cloud_pull_wait "$top"  # the previous lane's build products are still coming into this checkout: they are not for the snapshot half-there
cloud_work_ref 2>/dev/null || to_local "could not snapshot the working tree" 1
ship_t=$(date +%s)  # after the snapshot: a file of this second or before is in it (copy-back and pull compare content where they can, and use this for what the snapshot cannot know)
# what each process holds (the box's lane charges it): the caller's -m, else the measured estimate of this kind of job (tools/cloud_mem.py)
job_gb=${SP2_FWD_GB:-}; [ -n "$job_gb" ] || job_gb=$(uv run --no-project python "$here/cloud_mem.py" est "$all" 2>/dev/null) || job_gb=
lane_prio=${SP2_LANE_PRIO:-}
tmpref=refs/sp2-cloud/$$ jobid=lane-$short-$$  # known before the ship, which runs in a subshell
exec 8>&2 && export SHIP_MSG_FD=8  # the ship's stderr is a log; its "waiting for another job's upload" line goes to the caller's
if ! { bg cloud_ship_retry "$ref" "$jobid" 2>"$tmp/ship.log" && bg ssh_ "$box" "[ -d jobs/$jobid ]"; }; then
  tail -3 "$tmp/ship.log" >&2
  to_local "shipping to the box failed" 1
fi
t1=$(date +%s)
[ -z "${SP2_LANE_TRACE:-}" ] || cat "$tmp/ship.log" >&2
[ -n "${SP2_LANE_TRACE:-}" ] || { grep -E 'build products|S3|GitHub|patch|bundle' "$tmp/ship.log" >&2 || :; }  # what the ship moved, in one or two lines

vcpu=$(cat "$CLOUD_STATE/vcpu" 2>/dev/null || echo 0)
[ "$vcpu" -eq 0 ] || [ "$p" -le "$vcpu" ] || { echo "lane: $p processes asked, the box has $vcpu vCPUs: using $vcpu" >&2; p=$vcpu; }
cmd=
for a in "$@"; do cmd="$cmd $(q "$a")"; done
envs=
for n in $(compgen -e | grep '^SP2_' | grep -Ev '^SP2_(LANE|LOCAL|ON_BOX|WORKERS|CLOUD|SHIP|S3)'); do envs="$envs $n=$(q "${!n}")"; done
[ -z "$envs" ] || cmd="env$envs$cmd"
[ -z "$rel" ] || cmd="cd $(q "$rel") && $cmd"
echo "lane: forwarding to $box ($p of ${vcpu:-?} vCPUs; shipped in $((t1 - t0)) s)" >&2

( while sleep 60; do : > "$CLOUD_STATE/alive"; ledger_seen "$lane_iid"; done ) >/dev/null 2>&1 &
hb=$!
st=0
if [ "${SP2_SHIP_LEGACY:-0}" = 1 ]; then  # the attached protocol: one ssh for the job's life
  cloud_job_attached "$p" "$cmd" || st=$?
  if [ "$st" -eq 255 ]; then  # ssh's, or the job's own: the box knows
    waited=0
    while :; do
      bg cloud_status > "$tmp/status"; s=$(cat "$tmp/status")
      case $s in
        "EXIT "*) st=${s#EXIT }; break ;;
        RUNNING)
          [ $waited -lt 1200 ] || { echo "lane: lost the ssh to the box and the job is still running there (20 min); not running it twice" >&2; exit 1; }
          sleep "${SP2_LANE_POLL:-10}" & pid=$!; wait $pid; pid=; waited=$((waited + ${SP2_LANE_POLL:-10})) ;;
        *) to_local "ssh to the box failed (job: $s)" 1 ;;  # never started, or the box is gone
      esac
    done
  fi
else  # detached: the box runs it and publishes to S3; this side follows over short ssh calls (tools/cloud-follow.sh)
  if ! bg cloud_submit "$p" "$cmd"; then  # unknown whether it started: the box knows
    bg cloud_status_settled > "$tmp/status"; s=$(cat "$tmp/status")
    case $s in NOTSTARTED|UNREACHABLE) to_local "could not start the job on the box (job: $s)" 1 ;; esac  # RUNNING / EXIT: it did start, follow it
  fi
  bg cloud_follow || st=$?
fi
killtree "$hb"; hb=
t2=$(date +%s)
: > "$CLOUD_STATE/alive"; ledger_seen "$lane_iid"
ok=0
for try in 1 2 3; do
  if bg cloud_back_new "$top" "$ship_t" "$ref" "$short"; then ok=1; break; fi
  [ $try -eq 3 ] || { echo "lane: copying the results back failed (try $try of 3)" >&2; bg sleep 3; }
done
if [ $ok -eq 0 ]; then  # the job ran: not again here
  echo "lane: copying the results back failed 3 times; the job ran on the box (exit $st) and its files are not here" >&2
  [ "$st" -ne 0 ] || st=1
fi
if [ $ok -eq 1 ] && [ -s "$tmp/out_assets" ]; then  # the job wrote build products: they are in S3 as a set; pull them (the downlink), not as part of the results
  pull=(bash "$here/cloud-pull.sh" "$(cat "$tmp/out_assets")" --to "$top" --since "$ship_t" --alt "design/out/cloud/$short")
  if [ -z "${SP2_SHIP_AH:-}" ] && [ -f "$tmp/manifest" ]; then  # what the ship put on the box, by content: the pull keeps only what differs from it (the pull deletes the copy)
    cp "$tmp/manifest" "$CLOUD_STATE/pull-ship-$jobid" && pull+=(--ship "$CLOUD_STATE/pull-ship-$jobid")
  fi
  if [ "${SP2_PULL_WAIT:-0}" = 1 ]; then "${pull[@]}" >&2 || echo "lane: pulling the build products failed (tools/cloud-pull.sh $(cat "$tmp/out_assets") to retry)" >&2
  else "${pull[@]}" --bg >&2 8>&- 9>&-; fi  # in the background (without the ship message fd: a caller reading this pipe to its end would wait for the pull): SP2_PULL_WAIT=1 waits for it
fi
echo "lane: remote exit $st (ship $((t1 - t0)) s, job $((t2 - t1)) s, copy back $(($(date +%s) - t2)) s)" >&2
exit $st
