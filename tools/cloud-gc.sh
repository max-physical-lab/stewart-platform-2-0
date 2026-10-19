#!/bin/bash
# bash tools/cloud-gc.sh [-n]: list, then terminate, whatever tagged sp2=1 is
# still costing money in the cloud region (tools/cloud.env): instances (any
# state but terminated), open spot requests, volumes (a stopped or orphaned
# one bills by the GB), and the SSH rule left in the security group. -n lists
# and changes nothing. Run it after a cloud-run.sh that was killed hard, and
# now and then (`bash tools/cloud-gc.sh -n` should print nothing).
set -eu
main() {
  tool=cloud-gc
  dry=0
  case "${1:-}" in "") ;; -n) dry=1 ;; *) echo "usage: bash tools/cloud-gc.sh [-n]" >&2; exit 2 ;; esac
  . "$(dirname "$0")/cloud-lib.sh"
  found=0
  say() { found=1; if [ $dry -eq 1 ]; then echo "would: $*"; else echo "$*"; fi; }

  ids=$(cloud_active)
  for i in $ids; do
    say "terminate instance $(aws ec2 describe-instances --instance-ids "$i" --query 'Reservations[0].Instances[0].[InstanceId,InstanceType,State.Name,LaunchTime,InstanceLifecycle]' --output text | tr '\t' ' ')"
  done
  [ $dry -eq 1 ] || [ -z "$ids" ] || aws ec2 terminate-instances --instance-ids $ids >/dev/null

  reqs=$(aws ec2 describe-spot-instance-requests --filters Name=tag:sp2,Values=1 Name=state,Values=open,active,disabled \
    --query 'SpotInstanceRequests[].SpotInstanceRequestId' --output text)
  for r in $reqs; do say "cancel spot request $r"; done
  [ $dry -eq 1 ] || [ -z "$reqs" ] || aws ec2 cancel-spot-instance-requests --spot-instance-request-ids $reqs >/dev/null

  # Volumes of terminated instances go with them; what is left is available (detached) or stuck.
  vols=$(aws ec2 describe-volumes --filters Name=tag:sp2,Values=1 Name=status,Values=available,error \
    --query 'Volumes[].VolumeId' --output text)
  for v in $vols; do say "delete volume $v"; done
  if [ $dry -eq 0 ]; then for v in $vols; do aws ec2 delete-volume --volume-id "$v"; done; fi

  cidrs=$(aws ec2 describe-security-groups --group-ids "$CLOUD_SG" \
    --query 'SecurityGroups[0].IpPermissions[?FromPort==`22`].IpRanges[].CidrIp' --output text)
  if [ -z "$ids" ]; then
    for c in $cidrs; do
      say "revoke ssh from $c"
      [ $dry -eq 1 ] || aws ec2 revoke-security-group-ingress --group-id "$CLOUD_SG" --protocol tcp --port 22 --cidr "$c" >/dev/null
    done
  fi
  [ $found -eq 1 ] || echo "cloud-gc: nothing of sp2 left in $CLOUD_REGION"
}
main "$@"
