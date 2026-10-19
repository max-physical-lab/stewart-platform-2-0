#!/bin/bash
# tools/lane.sh's forwarder: the heavy job goes to the warm AWS box (tools/cloud-up.sh)
# instead of running on this Mac. Not called by hand:
#   lane-remote.sh --check                       exit 0 when the warm box is up (30 s cache); test-changed uses it
#   lane-remote.sh <fallback file> <p> <cmd …>   forward; the exit status is the job's. Anything but
#                                                a forwarded run leaves a reason in <fallback file>: lane.sh runs it here.
#
# Runs here, never forwarded: SP2_LOCAL=1 (an RTF / timing measurement sets it: the box is another
# CPU), the commands that are timing or serve (host.perf, timeline, space.bench, host.server), pytest
# on the Mac-pinned tests (`-m pinned`, or a named file with `mark.pinned`: digests of this Mac's rounding).
#
# Detection ($SP2_CLOUD_STATE, default ~/.cache/sp2-cloud; tools/cloud-state.sh): `lane` (cloud-up
# writes "<id> <ip>"; else one `aws describe-instances` finds the box and writes it), `alive` (its
# mtime, ≤ 30 s: no check), else one ssh (3 s); a failed one opens the door for this IP and tries again,
# then asks AWS whether the box is gone (`down`, 30 s: no more tries; the ledger line closes).
#
# Forwarding: the caller's checkout as @work (HEAD + the working tree, untracked included; a git bundle
# of what the box lacks, the build products when their hash is new: tools/cloud-ship.sh) into a worktree
# on the box, the command in the caller's relative cwd, the box's lane (~/lane.sh: a slot a vCPU)
# around it, the log streaming here, then every file the job wrote copied back to the same paths.
# One ssh connection serves all of it (CLOUD_MUX). An ssh failure (255), a ship or a copy-back that
# fails: the job runs here instead, with a one-line warning. The cloud never fails a job.
set -u
tool=lane
. "$(dirname "$0")/cloud-lib.sh"
. "$here/cloud-ship.sh"
export CLOUD_MUX=1
[ -z "${SP2_LANE_TRACE:-}" ] || { PS4='+ ${SECONDS}s ${FUNCNAME:-main}: '; set -x; }  # SP2_LANE_TRACE=1: where a forward's seconds go (stderr)
KEY=$CLOUD_KEY_FILE

discover() {  # no state: one AWS call finds a running warm box
  cloud_find_lane
  [ -n "$lane_id" ] && [ "$lane_ip" != None ] || return 1
  cloud_state_set "$lane_id" "$lane_ip" "$(iso_epoch "$lane_t")"
}
reach() {  # ssh to the box, 3 s; its vCPU count to $CLOUD_STATE/vcpu
  read -r _ ip < "$CLOUD_STATE/lane" || return 1
  CLOUD_MUX= CLOUD_CT=3 ssh_ "ubuntu@$ip" nproc > "$CLOUD_STATE/vcpu.new" 2>"$CLOUD_STATE/reach.err" && mv "$CLOUD_STATE/vcpu.new" "$CLOUD_STATE/vcpu"
}
probe() {  # 0: the box answers; 1: there is none; 2: there is one that does not answer
  if [ ! -f "$CLOUD_STATE/lane" ]; then
    discover 2>/dev/null || return 1
  fi
  reach && return 0
  tmp=$(mktemp -d "${TMPDIR:-/tmp}/sp2-lane.XXXXXX")  # this IP may have moved: open the door once more
  cloud_open_door 2>/dev/null; rm -rf "$tmp"
  reach && return 0
  cloud_find_lane 2>/dev/null
  [ -n "$lane_id" ] && return 2
  cloud_state_clear; return 1
}
boot() {  # a job is waiting and there is no box: start one (cloud-up reuses one that is up; one boot at a time)
  echo "lane: no AWS box; booting one for this job (idle stop 5 min)" >&2
  lockf -k "$CLOUD_STATE/boot.lock" bash "$here/cloud-up.sh" --idle-min 5 >&2 || return 1
  [ -f "$CLOUD_STATE/lane" ] && reach
}
# box_up [boot]: 0 when a box answers; with `boot`, one is started when there is none
box_up() {
  [ -f "$KEY" ] || return 1
  if [ -f "$CLOUD_STATE/lane" ] && [ "$(mtime_age "$CLOUD_STATE/alive")" -lt 30 ]; then return 0; fi
  [ "$(mtime_age "$CLOUD_STATE/down")" -ge 30 ] || return 1  # a failed boot or a box that would not answer: 30 s of local
  probe; r=$?
  if [ $r -eq 1 ] && [ "${1:-}" = boot ]; then boot || { : > "$CLOUD_STATE/down"; return 1; }; r=0; fi
  [ $r -eq 0 ] || { : > "$CLOUD_STATE/down"; return 1; }
  : > "$CLOUD_STATE/alive"; ledger_seen "$(cut -d' ' -f1 "$CLOUD_STATE/lane")"
}

case ${1:-} in
  --check) box_up; exit ;;  # the box is up now (no boot)
  --available) [ -f "$KEY" ] && cloud_budget_ok 2>/dev/null; exit ;;  # a job may go to the cloud (test-changed's default)
esac
FB=$1 p=$2; shift 2
to_local() {  # to_local <reason> <warn 0|1>
  echo "$1" > "$FB"
  [ "$2" -eq 0 ] || echo "lane: $1; running here" >&2
  exit 0
}
all="$*"
# policy: what runs here
case $all in *host.perf*|*timeline*|*space.bench*|*host.server*|*"npm run serve"*) to_local "timing/serving command" 0 ;; esac
if printf '%s' "$all" | sed 's/not  *pinned//g' | grep -Eq "(^|[ '\"=(])pinned([ '\"):]|\$)"; then to_local "pinned tests" 0; fi
case $all in *pytest*) for a in "$@"; do case $a in *.py) [ ! -f "$a" ] || ! grep -Eq '^(@pytest\.mark\.pinned|pytestmark.*pinned)' "$a" || to_local "pinned tests ($a)" 0 ;; esac; done ;; esac
box_up boot || to_local "no AWS box" 0

top=$(git rev-parse --show-toplevel 2>/dev/null) || to_local "not a git checkout" 0
rel=$(git rev-parse --show-prefix)
tmp=$(mktemp -d "${TMPDIR:-/tmp}/sp2-lane.XXXXXX")
tmpref= jobid= pid=
read -r _ ip < "$CLOUD_STATE/lane"
box=ubuntu@$ip
cleanup() {
  trap '' INT TERM
  [ -z "$jobid" ] || ssh_ "$box" "sh -s -- finish $jobid" < "$here/cloud-job.sh" >/dev/null 2>&1 || :
  [ -z "$tmpref" ] || git update-ref -d "$tmpref" 2>/dev/null || :
  rm -rf "$tmp"
}
trap cleanup EXIT
trap '[ -z "$pid" ] || kill $pid 2>/dev/null || :; exit 130' INT TERM

t0=$(date +%s)
cloud_work_ref 2>/dev/null || to_local "could not snapshot the working tree" 1
if ! { cloud_ship "$ref" "lane-$short-$$" 2>"$tmp/ship.log" && ssh_ "$box" "[ -d jobs/$jobid ]"; }; then
  tail -3 "$tmp/ship.log" >&2
  to_local "shipping to the box failed" 1
fi
t1=$(date +%s)
[ -z "${SP2_LANE_TRACE:-}" ] || cat "$tmp/ship.log" >&2

vcpu=$(cat "$CLOUD_STATE/vcpu" 2>/dev/null || echo 0)
[ "$vcpu" -eq 0 ] || [ "$p" -le "$vcpu" ] || { echo "lane: $p processes asked, the box has $vcpu vCPUs: using $vcpu" >&2; p=$vcpu; }
cmd=
for a in "$@"; do cmd="$cmd $(q "$a")"; done
envs=
for n in $(compgen -e | grep '^SP2_' | grep -Ev '^SP2_(LANE|LOCAL|ON_BOX|WORKERS|CLOUD)'); do envs="$envs $n=$(q "${!n}")"; done
[ -z "$envs" ] || cmd="env$envs$cmd"
[ -z "$rel" ] || cmd="cd $(q "$rel") && $cmd"
echo "lane: forwarding to $box ($p of ${vcpu:-?} vCPUs; shipped in $((t1 - t0)) s)" >&2

st=0
cloud_job "$p" "$cmd" || st=$?
[ "$st" -ne 255 ] || to_local "ssh to the box failed mid-job" 1
t2=$(date +%s)
if ! cloud_back_new "$top"; then to_local "copying the results back failed" 1; fi
echo "lane: remote exit $st (ship $((t1 - t0)) s, job $((t2 - t1)) s, copy back $(($(date +%s) - t2)) s)" >&2
exit $st
