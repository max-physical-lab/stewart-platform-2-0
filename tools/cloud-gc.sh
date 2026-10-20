#!/bin/bash
# bash tools/cloud-gc.sh [-n]: list, then terminate, whatever tagged sp2=1 is
# still costing money in the cloud region (tools/cloud.env): instances (any
# state but terminated; the warm box, when it is STOPPED, is kept for 24 h: it
# holds the assets and venvs the next start reuses), spot requests (a kept
# box's persistent request stays), volumes (a stopped or orphaned
# one bills by the GB), and the SSH rule left in the security group. -n lists
# and changes nothing. Run it after a cloud-run.sh that was killed hard, and
# now and then (`bash tools/cloud-gc.sh -n` should print nothing).
set -eu
# stopped_under_24h <row>: 0 when the box stopped less than 24 h ago ("User initiated (2026-10-21 03:33:22 GMT)"
# is the 7th+ field of the row); an unreadable time counts as recent (a box is never deleted on a guess).
stopped_under_24h() {
  local t e
  t=$(printf '%s' "$1" | sed -n 's/.*(\([0-9-]* [0-9:]*\) GMT).*/\1/p')
  [ -n "$t" ] || return 0
  e=$(iso_epoch "${t% *}T${t#* }")
  [ $(( $(date +%s) - e )) -lt 86400 ]
}
main() {
  tool=cloud-gc
  dry=0
  case "${1:-}" in "") ;; -n) dry=1 ;; *) echo "usage: bash tools/cloud-gc.sh [-n]" >&2; exit 2 ;; esac
  . "$(dirname "$0")/cloud-lib.sh"
  found=0
  say() { found=1; if [ $dry -eq 1 ]; then echo "would: $*"; else echo "$*"; fi; }

  ids= keep=
  for i in $(cloud_active); do
    row=$(aws ec2 describe-instances --instance-ids "$i" --query 'Reservations[0].Instances[0].[InstanceId,InstanceType,State.Name,LaunchTime,InstanceLifecycle,Tags[?Key==`sp2-role`]|[0].Value,StateTransitionReason]' --output text | tr '\t' ' ')
    set -- $row
    if [ "${3:-}" = stopped ] && [ "${6:-}" = lane ] && stopped_under_24h "$row"; then keep="$keep $i"; continue; fi
    # a lane box that is up may be under a batch or a job: only its idle watchdog / hard cap / cloud-batch stop it
    # (2026-10-20: a stop under a running batch killed its jobs); `cloud-up.sh --terminate --force` is the deliberate way
    case "${3:-}" in running|pending) if [ "${6:-}" = lane ]; then echo "keeping running lane box $i (the idle watchdog stops it)"; keep="$keep $i"; continue; fi ;; esac
    say "terminate instance $row"
    ids="$ids $i"
  done
  [ $dry -eq 1 ] || [ -z "$ids" ] || aws ec2 terminate-instances --instance-ids $ids >/dev/null

  # a persistent spot request outlives its stopped instance: cancel those whose instance is not kept
  reqs=
  while read -r r inst; do
    [ -n "$r" ] || continue
    case " $keep " in *" $inst "*) continue ;; esac
    reqs="$reqs $r"
  done <<EOF
$(aws ec2 describe-spot-instance-requests --filters Name=tag:sp2,Values=1 Name=state,Values=open,active,disabled \
    --query 'SpotInstanceRequests[].[SpotInstanceRequestId,InstanceId]' --output text)
EOF
  for r in $reqs; do say "cancel spot request $r"; done
  [ $dry -eq 1 ] || [ -z "$reqs" ] || aws ec2 cancel-spot-instance-requests --spot-instance-request-ids $reqs >/dev/null

  # Volumes of terminated instances go with them; what is left is available (detached) or stuck.
  vols=$(aws ec2 describe-volumes --filters Name=tag:sp2,Values=1 Name=status,Values=available,error \
    --query 'Volumes[].VolumeId' --output text)
  for v in $vols; do say "delete volume $v"; done
  if [ $dry -eq 0 ]; then for v in $vols; do aws ec2 delete-volume --volume-id "$v"; done; fi

  cidrs=$(aws ec2 describe-security-groups --group-ids "$CLOUD_SG" \
    --query 'SecurityGroups[0].IpPermissions[?FromPort==`22`].IpRanges[].CidrIp' --output text)
  if [ -z "$(cloud_running | tr -d '[:space:]')" ]; then
    for c in $cidrs; do
      say "revoke ssh from $c"
      [ $dry -eq 1 ] || aws ec2 revoke-security-group-ingress --group-id "$CLOUD_SG" --protocol tcp --port 22 --cidr "$c" >/dev/null
    done
  fi
  [ $found -eq 1 ] || echo "cloud-gc: nothing of sp2 left in $CLOUD_REGION"
}
main "$@"
