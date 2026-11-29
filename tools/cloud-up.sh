#!/bin/bash
# bash tools/cloud-up.sh [flags]: the warm lane. Starts one tagged box (sp2-role=lane;
# spot, c8g.8xlarge) and bootstraps it (tools/cloud-boot.sh), or finds the one
# already up and says so. tools/cloud-run.sh sends its jobs there while it is up.
# It STOPS itself (not terminates: the disk keeps ~/assets, the venvs, sp2.git and the caches) after
# --idle-min minutes of no activity (default 5: tools/cloud-idle.sh) and after --max-min (default 240) from
# its start or the last batch lease renewal, whichever is later (cloud-job.sh lease re-arms it); the next cloud-up/lane starts the stopped box again (new IP) and only launches
# a new one when there is none or it cannot start (tools/cloud-gc.sh terminates one stopped > 24 h).
# `bash tools/cloud-up.sh --down` stops it now, `--terminate` terminates it: both REFUSE (exit 3) while a cloud-batch run or a
# job is using the box (tools/cloud-guard.sh) unless --force; only a batch run's own end passes (--batch-finish <lease name>).
# Sessions and agents never stop the box: the idle watchdog and cloud-batch do. Prints the instance id and ip.
#
# Flags:  -t TYPE   instance type (default c8g.8xlarge)     --on-demand / --fallback  as in cloud-run.sh
#         --idle-min N   --max-min N   --down (stop)   --terminate   --dry-run (validate the launch spec, spend nothing)
#         --force (stop/terminate although busy)   --batch-finish NAME (cloud-batch's own end)
#         --check   exit 0 when the lane box is running and answers ssh, printing its uptime in s (cloud-batch asks before it starts each job)
#         --lease NAME / --release NAME   hold the running box (cloud-batch renews one every minute) / drop the hold
set -eu
main() {
  tool=cloud-up
  . "$(dirname "$0")/cloud-lib.sh"
  . "$here/cloud-guard.sh"
  type= od=0 fb=0 max=240 idle=5 down=0 term=0 dry=0 force=0 fin= lease= release= check=0 asked=
  while [ $# -gt 0 ]; do case $1 in
    -t) type=${2:?} asked=1; shift 2 ;;
    --on-demand) od=1; shift ;;
    --fallback) fb=1; shift ;;
    --idle-min) idle=${2:?}; shift 2 ;;
    --max-min) max=${2:?}; shift 2 ;;
    --down) down=1; shift ;;
    --terminate) down=1 term=1; shift ;;
    --dry-run) dry=1; shift ;;
    --force) force=1; shift ;;
    --check) check=1; shift ;;
    --batch-finish) fin=${2:?}; shift 2 ;;
    --lease) lease=${2:?}; shift 2 ;;
    --release) release=${2:?}; shift 2 ;;
    *) echo "usage: bash tools/cloud-up.sh [-t type] [--on-demand|--fallback] [--idle-min N] [--max-min N] [--down|--terminate [--force|--batch-finish NAME]] [--lease NAME|--release NAME] [--check] [--dry-run]" >&2; exit 2 ;;
  esac; done
  case "$idle$max" in ''|*[!0-9]*) echo "$tool: minutes must be numbers" >&2; exit 2 ;; esac
  [ "$idle" -ge 1 ] || { echo "$tool: --idle-min 0 would never stop on idle" >&2; exit 2; }
  mode=spot; [ $od -eq 0 ] || mode=od
  [ -n "$type" ] || { type=$CLOUD_TYPE; [ $od -eq 0 ] || type=$CLOUD_OD_TYPE; }
  tmp=$(mktemp -d "${TMPDIR:-/tmp}/sp2-cloud.XXXXXX")
  iid= cidr= tmpref= jobid= box=
  trap cloud_cleanup EXIT
  if [ $dry -eq 1 ]; then cloud_dry $mode "$type" lane "$max" "$idle"; exit $?; fi
  cloud_find_lane || { echo "$tool: AWS did not answer (describe-instances failed 3 times)" >&2; exit 1; }
  if [ $check -eq 1 ]; then
    [ -n "$lane_id" ] && [ "$lane_ip" != None ] || exit 1
    cloud_open_door 2>/dev/null || :
    CLOUD_CT=5 ssh_ "ubuntu@$lane_ip" "cut -d. -f1 /proc/uptime" 2>/dev/null || exit $?  # (prints the box's uptime in s: cloud-batch tells a box that restarted under a job)
    CLOUD_CT=5 cloud_prep "ubuntu@$lane_ip" check || { echo "$tool: $lane_id lacks its needrestart override (tools/cloud-prep.sh): not a box to take a job; cloud-up (without --check) runs the prep" >&2; exit 4; }
    exit 0
  fi
  if [ -n "$lease$release" ]; then  # hold the running box / drop the hold (no box: nothing to hold, the caller finds out at its next job)
    [ -n "$lane_id" ] || { echo "$tool: no lane up to hold" >&2; exit 1; }
    cloud_open_door 2>/dev/null || :
    if [ -n "$lease" ]; then cloud_lease "$lane_ip" "$lease"; else cloud_lease "$lane_ip" "$release" release; fi
    exit $?
  fi
  if [ $down -eq 1 ]; then
    [ -n "$lane_id" ] || { echo "$tool: no lane up"; exit 0; }
    if [ $force -eq 0 ]; then
      if ! why=$(cloud_may_stop "$lane_ip" "$fin"); then
        echo "$tool: refused to stop $lane_id: $why (--force overrides; only cloud-batch's own end and the idle watchdog stop the box)" >&2; exit 3
      fi
    fi
    if [ $term -eq 1 ]; then
      aws ec2 terminate-instances --instance-ids "$lane_id" >/dev/null && { ledger_close "$lane_id"; cloud_state_clear; echo "$tool: terminated $lane_id"; }
    else
      if aws ec2 stop-instances --instance-ids "$lane_id" >/dev/null; then
        ledger_close "$lane_id"; cloud_state_clear; echo "$tool: stopped $lane_id (disk kept; --terminate to delete)"
      else  # a one-time spot box (launched before stop-on-idle) cannot stop: terminate it, never leave it running
        aws ec2 terminate-instances --instance-ids "$lane_id" >/dev/null && { ledger_close "$lane_id"; cloud_state_clear; echo "$tool: terminated $lane_id (it could not stop)"; }
      fi
    fi
    exit 0
  fi
  cloud_resume_lock  # one starter at a time (resume, resize, replace): a second `up` finds the box up when it gets the lock
  cloud_find_lane || { echo "$tool: AWS did not answer (describe-instances failed 3 times)" >&2; exit 1; }
  if [ -n "$lane_id" ]; then cloud_attach_profile "$lane_id" || echo "$tool: could not attach $CLOUD_PROFILE to $lane_id (build products will go over ssh)" >&2
    cloud_state_set "$lane_id" "$lane_ip" "$(iso_epoch "$lane_t")"
    cloud_prep "ubuntu@$lane_ip" || { echo "$tool: $lane_id failed its start-up prep (tools/cloud-prep.sh)" >&2; exit 1; }
    echo "$tool: lane already up: $lane_id $lane_ip"; exit 0; fi
  [ -f "$CLOUD_KEY_FILE" ] || { echo "$tool: no key $CLOUD_KEY_FILE" >&2; exit 1; }
  cloud_open_door
  if [ -n "$asked" ] && [ $od -eq 0 ]; then  # -t: the box follows the queue. A replace destroys the stopped box, so the new one must be startable first
    cloud_budget_ok || exit 1
    cloud_fit_stopped "$type" || { echo "$tool: AWS did not answer while sizing the stopped box" >&2; exit 1; }
  fi
  rrc=0; cloud_resume || rrc=$?
  if [ $rrc -eq 0 ]; then
    cloud_state_set "$iid" "${box#*@}"
    echo "$tool: lane up: $iid $box"
    iid=  # it stays
    exit 0
  fi
  [ $rrc -ne 2 ] || { cloud_resume_unlock; exit 1; }  # (the quota is full; cloud_resume said so)
  cloud_resume_unlock  # (a new box is launched without the lock: its boot takes minutes)
  cloud_start $mode "$type" lane "$max" "$idle" lane $fb || exit 1  # a failure terminates it (the trap)
  cloud_state_set "$iid" "${box#*@}"  # tools/lane.sh finds the box here
  echo "$tool: lane up: $iid $box"
  iid=  # it stays
}
main "$@"
exit
