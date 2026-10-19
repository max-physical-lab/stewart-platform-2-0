# Sourced (`. tools/cloud-lib.sh`, bash) by tools/cloud-run.sh, cloud-up.sh and
# cloud-gc.sh: the AWS account's names (tools/cloud.env), the ssh wrapper, the
# SSH door (the security group, opened to this caller's IP only), the launch
# spec and the cleanup that ends a run. The caller sets $tool (for messages)
# and, for cloud_cleanup, $iid (an instance this script owns and terminates),
# $box + $jobid (a job on a box that goes on), $cidr, $tmp, $tmpref.
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$here/cloud.env"
. "$here/cloud-state.sh"

export AWS_PAGER="" AWS_DEFAULT_REGION=$CLOUD_REGION
q() { printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"; }  # one shell word, quotes and all
ssh_() {  # a throwaway host: its key changes every run, so it is not remembered
  ssh -i "$CLOUD_KEY_FILE" -o BatchMode=yes -o ConnectTimeout=${CLOUD_CT:-10} -o ServerAliveInterval=30 -o ServerAliveCountMax=6 \
    -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR $(mux_opts) "$@"
}
mux_opts() {  # CLOUD_MUX=1 (tools/lane-remote.sh): one ssh connection shared by a forwarded job's calls
  [ -z "${CLOUD_MUX:-}" ] || echo "-o ControlMaster=auto -o ControlPath=$CLOUD_STATE/cm-%C -o ControlPersist=45"
}

# Instances of this project that still cost money (any state but terminated).
cloud_active() {
  aws ec2 describe-instances --filters Name=tag:sp2,Values=1 \
    Name=instance-state-name,Values=pending,running,stopping,stopped,shutting-down \
    --query 'Reservations[].Instances[].InstanceId' --output text
}
# cloud_find_lane: sets $lane_id / $lane_ip to the running warm box (empty: none). 1 when AWS did not
# answer (3 tries): "no box" is then unknown, not true (callers: not "there is none, boot one").
cloud_find_lane() {
  local out i=0
  lane_id= lane_ip= lane_t=
  until out=$(aws ec2 describe-instances --filters Name=tag:sp2,Values=1 Name=tag:sp2-role,Values=lane \
      Name=instance-state-name,Values=running --query 'Reservations[].Instances[].[InstanceId,PublicIpAddress,LaunchTime]' --output text); do
    i=$((i + 1)); [ $i -lt 3 ] || return 1
    sleep 2
  done
  read -r lane_id lane_ip lane_t <<< "$(printf '%s\n' "$out" | head -1)" || :
  lane_id=${lane_id:-} lane_ip=${lane_ip:-} lane_t=${lane_t:-}
}

# cloud_open_door: SSH from this caller's /32 only. Sets $cidr. With no box up, the rules of
# earlier callers (a home IP that moved, a lane that idled out) go first.
cloud_open_door() {
  _ip=$(curl -fsS --max-time 10 https://checkip.amazonaws.com | tr -d '[:space:]') || return 1
  cidr=$_ip/32
  if [ -z "$(cloud_active | tr -d '[:space:]')" ]; then
    for c in $(aws ec2 describe-security-groups --group-ids "$CLOUD_SG" \
        --query 'SecurityGroups[0].IpPermissions[?FromPort==`22`].IpRanges[].CidrIp' --output text); do
      aws ec2 revoke-security-group-ingress --group-id "$CLOUD_SG" --protocol tcp --port 22 --cidr "$c" >/dev/null
    done
  fi
  aws ec2 authorize-security-group-ingress --group-id "$CLOUD_SG" --protocol tcp --port 22 --cidr "$cidr" \
    >/dev/null 2>"$tmp/door.err" || grep -q Duplicate "$tmp/door.err" || { cat "$tmp/door.err" >&2; return 1; }
}
# cloud_close_door: take the /32 away unless a box is still up (the lane shares the rule).
cloud_close_door() {
  [ -n "${cidr:-}" ] || return 0
  [ -z "$(cloud_active | tr -d '[:space:]')" ] || return 0
  aws ec2 revoke-security-group-ingress --group-id "$CLOUD_SG" --protocol tcp --port 22 --cidr "$cidr" >/dev/null
}

# cloud_userdata <file> <max-min> <idle-min>: the box's own shutdown clock (hard cap), and with
# idle-min > 0 the idle watchdog (tools/cloud-idle.sh).
cloud_userdata() {
  printf '#!/bin/sh\nshutdown -h +%s\n' "$2" > "$1"
  [ "$3" -gt 0 ] || return 0
  { echo "echo $3 > /etc/sp2-idle-min"; echo "cat > /usr/local/bin/sp2-idle.sh <<'SP2_EOF'"; cat "$here/cloud-idle.sh"
    echo SP2_EOF; echo "systemd-run --unit sp2-idle sh /usr/local/bin/sp2-idle.sh"; } >> "$1"
}

# cloud_launch <spot|od> <type> <role: lane|oneshot> <user-data file> <label> [--dry-run]: the
# instance id (or, dry, the aws error text: DryRunOperation = the spec is accepted).
cloud_launch() {
  local m=$1 t=$2 role=$3 ud=$4 label=$5; shift 5
  local tags="{Key=sp2,Value=1},{Key=sp2-role,Value=$role},{Key=Name,Value=sp2-cloud-$label}"
  local spec=("ResourceType=instance,Tags=[$tags]" "ResourceType=volume,Tags=[$tags]") market=()
  if [ "$m" = spot ]; then
    spec+=("ResourceType=spot-instances-request,Tags=[$tags]")
    market=(--instance-market-options 'MarketType=spot,SpotOptions={SpotInstanceType=one-time,InstanceInterruptionBehavior=terminate}')
  fi
  # one --tag-specifications with every spec after it: a repeated flag keeps only the LAST (the spot request), leaving the instance untagged
  local tspec=(--tag-specifications "${spec[@]}")
  aws ec2 run-instances "$@" --image-id "${CLOUD_AMI_CACHE:-$CLOUD_AMI}" --instance-type "$t" --key-name "$CLOUD_KEY_NAME" \
    --security-group-ids "$CLOUD_SG" --count 1 --instance-initiated-shutdown-behavior terminate \
    --metadata-options HttpTokens=required,HttpPutResponseHopLimit=1 \
    --block-device-mappings "DeviceName=/dev/sda1,Ebs={VolumeSize=$CLOUD_DISK_GB,VolumeType=gp3,DeleteOnTermination=true}" \
    --user-data "file://$ud" ${market[@]+"${market[@]}"} "${tspec[@]}" --query 'Instances[0].InstanceId' --output text
}
# cloud_dry <spot|od> <type> <role> <max> <idle>: validate the exact spec, spend nothing.
cloud_dry() {
  cloud_userdata "$tmp/user-data" "$4" "$5"
  out=$(cloud_launch "$1" "$2" "$3" "$tmp/user-data" dry --dry-run 2>&1) || :
  case $out in *DryRunOperation*) echo "$tool: dry run OK: $1 $2 ($3) in $CLOUD_REGION, hard cap $4 min, idle $5 min, disk $CLOUD_DISK_GB GB" ;;
    *) echo "$out" >&2; return 1 ;; esac
}
# cloud_start <spot|od> <type> <role> <max> <idle> <label> <fallback 0|1>: launch, wait, boot. Sets $iid, $box, $mode.
cloud_start() {
  mode=$1 _t=$2
  cloud_budget_ok || return 1
  cloud_userdata "$tmp/user-data" "$4" "$5"
  if ! iid=$(cloud_launch "$mode" "$_t" "$3" "$tmp/user-data" "$6" 2>"$tmp/launch.err"); then
    if [ "$mode" = spot ] && [ "$7" = 1 ]; then
      echo "$tool: no spot $_t ($(tail -1 "$tmp/launch.err")); on demand $CLOUD_OD_TYPE" >&2
      mode=od _t=$CLOUD_OD_TYPE
      iid=$(cloud_launch od "$_t" "$3" "$tmp/user-data" "$6") || { iid=; return 1; }
    else cat "$tmp/launch.err" >&2; iid=; return 1; fi
  fi
  ledger_open "$iid"
  echo "$tool: $mode $_t $iid, hard cap $4 min, idle $5 min" >&2
  aws ec2 wait instance-running --instance-ids "$iid"
  ip=$(aws ec2 describe-instances --instance-ids "$iid" --query 'Reservations[0].Instances[0].PublicIpAddress' --output text)
  box=ubuntu@$ip
  for i in $(seq 60); do ssh_ "$box" true 2>/dev/null && break; [ "$i" -lt 60 ] || { echo "$tool: ssh to $ip never came up" >&2; return 1; }; sleep 5; done
  ssh_ "$box" "NODE_VERSION=$(node --version) sh -s" < "$here/cloud-boot.sh"
}

# cloud_cleanup: the EXIT trap. A job on a box that goes on is finished (stopped, removed); an
# instance this script owns is terminated first of all (the money), then the door closes and
# the local scratch goes. A step that fails says so; tools/cloud-gc.sh sweeps what it left,
# and the box's own `shutdown -h +MAX` ends it in the end anyway.
cloud_cleanup() {
  trap '' INT TERM
  if [ -n "${iid:-}" ]; then
    aws ec2 terminate-instances --instance-ids "$iid" >/dev/null \
      && ledger_close "$iid" && echo "$tool: terminated $iid" >&2 \
      || echo "$tool: TERMINATING $iid FAILED: run tools/cloud-gc.sh now" >&2
  elif [ -n "${jobid:-}" ] && [ -n "${box:-}" ]; then
    ssh_ "$box" "sh -s -- finish $jobid" < "$here/cloud-job.sh" 2>/dev/null \
      || echo "$tool: could not remove job $jobid on $box (it goes with the box)" >&2
  fi
  cloud_close_door || echo "$tool: closing SSH from ${cidr:-?} failed (tools/cloud-gc.sh does)" >&2
  [ -z "${tmpref:-}" ] || git update-ref -d "$tmpref" 2>/dev/null || :
  [ -z "${tmp:-}" ] || rm -rf "$tmp"
}
