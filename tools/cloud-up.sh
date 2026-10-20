#!/bin/bash
# bash tools/cloud-up.sh [flags]: the warm lane. Starts one tagged box (sp2-role=lane;
# spot, c8g.8xlarge) and bootstraps it (tools/cloud-boot.sh), or finds the one
# already up and says so. tools/cloud-run.sh sends its jobs there while it is up.
# It STOPS itself (not terminates: the disk keeps ~/assets, the venvs, sp2.git and the caches) after
# --idle-min minutes of no activity (default 5: tools/cloud-idle.sh) and, whatever happens, after
# --max-min (default 240); the next cloud-up/lane starts the stopped box again (new IP) and only launches
# a new one when there is none or it cannot start (tools/cloud-gc.sh terminates one stopped > 24 h).
# `bash tools/cloud-up.sh --down` stops it now, `--terminate` terminates it. Prints the instance id and ip.
#
# Flags:  -t TYPE   instance type (default c8g.8xlarge)     --on-demand / --fallback  as in cloud-run.sh
#         --idle-min N   --max-min N   --down (stop)   --terminate   --dry-run (validate the launch spec, spend nothing)
set -eu
main() {
  tool=cloud-up
  . "$(dirname "$0")/cloud-lib.sh"
  type= od=0 fb=0 max=240 idle=5 down=0 term=0 dry=0
  while [ $# -gt 0 ]; do case $1 in
    -t) type=${2:?}; shift 2 ;;
    --on-demand) od=1; shift ;;
    --fallback) fb=1; shift ;;
    --idle-min) idle=${2:?}; shift 2 ;;
    --max-min) max=${2:?}; shift 2 ;;
    --down) down=1; shift ;;
    --terminate) down=1 term=1; shift ;;
    --dry-run) dry=1; shift ;;
    *) echo "usage: bash tools/cloud-up.sh [-t type] [--on-demand|--fallback] [--idle-min N] [--max-min N] [--down|--terminate] [--dry-run]" >&2; exit 2 ;;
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
  if [ $down -eq 1 ]; then
    [ -n "$lane_id" ] || { echo "$tool: no lane up"; exit 0; }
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
  if [ -n "$lane_id" ]; then cloud_attach_profile "$lane_id" || echo "$tool: could not attach $CLOUD_PROFILE to $lane_id (build products will go over ssh)" >&2
    cloud_state_set "$lane_id" "$lane_ip" "$(iso_epoch "$lane_t")"; echo "$tool: lane already up: $lane_id $lane_ip"; exit 0; fi
  [ -f "$CLOUD_KEY_FILE" ] || { echo "$tool: no key $CLOUD_KEY_FILE" >&2; exit 1; }
  cloud_open_door
  if cloud_resume; then
    cloud_state_set "$iid" "${box#*@}"
    echo "$tool: lane up: $iid $box"
    iid=  # it stays
    exit 0
  fi
  cloud_start $mode "$type" lane "$max" "$idle" lane $fb || exit 1  # a failure terminates it (the trap)
  cloud_state_set "$iid" "${box#*@}"  # tools/lane.sh finds the box here
  echo "$tool: lane up: $iid $box"
  iid=  # it stays
}
main "$@"
exit
