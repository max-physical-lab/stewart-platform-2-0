# Sourced (`. tools/cloud-lib.sh`, bash) by tools/cloud-run.sh, cloud-up.sh and
# cloud-gc.sh: the AWS account's names (tools/cloud.env), the ssh wrapper, the
# SSH door (the security group, opened to this caller's IP only), the launch
# spec and the cleanup that ends a run. The caller sets $tool (for messages)
# and, for cloud_cleanup, $iid (an instance this script owns and terminates),
# $box + $jobid (a job on a box that goes on), $cidr, $tmp, $tmpref.
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$here/cloud.env"
. "$here/cloud-state.sh"
. "$here/cloud-fit.sh"  # cloud_type_of, cloud_fit_stopped (the box follows the queue)

export AWS_PAGER="" AWS_DEFAULT_REGION=$CLOUD_REGION
q() { printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"; }  # one shell word, quotes and all
# (a box under load answers slowly, not never: at load 54 on 32 cores the handshake outlasted 10 s and ssh to it timed out. 20 s to connect; a connection that goes quiet is dropped
# after SAI x SAC = 15 x 8 = 120 s, not 180; callers that must know fast pass CLOUD_CT / CLOUD_SAI / CLOUD_SAC)
_ssh_raw() {  # a throwaway host: its key changes every run, so it is not remembered
  ssh -i "$CLOUD_KEY_FILE" -o BatchMode=yes -o ConnectTimeout=${CLOUD_CT:-20} -o ServerAliveInterval=${CLOUD_SAI:-15} -o ServerAliveCountMax=${CLOUD_SAC:-8} \
    -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR $(mux_opts) "$@"
}
# ssh_: every caller's ssh. The SSH rule in the security group holds this caller's /32 (cloud_open_door), and the box may outlive
# it: when oscar's IP changes, the warm box drops the new address (a connect timeout, exit 255) while the rule still names the old
# one. So a connect failure (255 within the connect timeout, i.e. before any of the caller's stdin was read) checks whether
# the current /32 is in the rule, and if it is not, reopens it and retries once. A 255 with the rule in place (a refusal, a
# remote exit) is returned as it is; the check is cached for SP2_DOOR_CACHE_S (15) seconds so a box that is gone costs no more.
ssh_() {
  local rc=0 t0=$SECONDS d=0
  _ssh_raw "$@" || rc=$?
  [ $rc -eq 255 ] && [ $((SECONDS - t0)) -le $((${CLOUD_CT:-20} + 3)) ] && [ -z "${SP2_NO_DOOR_RETRY:-}" ] || return $rc
  [ "$(mtime_age "$CLOUD_STATE/door-ok")" -ge "${SP2_DOOR_CACHE_S:-15}" ] || return $rc
  [ "$(mtime_age "$CLOUD_STATE/door-unknown")" -ge "${SP2_DOOR_UNKNOWN_S:-60}" ] || return $rc  # (could not tell a moment ago: not every ssh failure asks again)
  cloud_door_open || d=$?
  if [ $d -eq 0 ]; then : > "$CLOUD_STATE/door-ok"; return $rc; fi
  if [ $d -ne 1 ]; then : > "$CLOUD_STATE/door-unknown"; return $rc; fi
  echo "${tool:-cloud}: ssh failed and this machine's IP is not in the SSH rule; reopening it and trying once more" >&2
  cloud_open_door 2>/dev/null || return $rc
  : > "$CLOUD_STATE/door-ok"
  _ssh_raw "$@"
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
# Instances that hold the SSH door open: a stopped warm box does not.
cloud_running() {
  aws ec2 describe-instances --filters Name=tag:sp2,Values=1 Name=instance-state-name,Values=pending,running \
    --query 'Reservations[].Instances[].InstanceId' --output text
}
# cloud_find_lane: sets $lane_id / $lane_ip to the running warm box (empty: none). 1 when AWS did not
# answer (3 tries): "no box" is then unknown, not true (callers: not "there is none, boot one").
cloud_find_lane() {
  local out i=0
  lane_id= lane_ip= lane_t= lane_type=
  until out=$(aws ec2 describe-instances --filters Name=tag:sp2,Values=1 Name=tag:sp2-role,Values=lane \
      Name=instance-state-name,Values=running --query 'Reservations[].Instances[].[InstanceId,PublicIpAddress,LaunchTime,InstanceType]' --output text); do
    i=$((i + 1)); [ $i -lt 3 ] || return 1
    sleep 2
  done
  read -r lane_id lane_ip lane_t lane_type <<< "$(printf '%s\n' "$out" | head -1)" || :
  lane_id=${lane_id:-} lane_ip=${lane_ip:-} lane_t=${lane_t:-} lane_type=${lane_type:-}
}

# cloud_find_stopped: sets $stopped_id to the warm box that is stopped (a stopping one is waited for), empty: none.
cloud_find_stopped() {
  local out
  stopped_id=
  out=$(aws ec2 describe-instances --filters Name=tag:sp2,Values=1 Name=tag:sp2-role,Values=lane \
    Name=instance-state-name,Values=stopped,stopping --query 'Reservations[].Instances[].[LaunchTime,InstanceId,State.Name]' --output text) || return 1
  out=$(printf '%s\n' "$out" | sort | tail -1)
  [ -n "$out" ] || return 0
  stopped_id=$(printf '%s' "$out" | cut -f2)
  case $out in *stopping) aws ec2 wait instance-stopped --instance-ids "$stopped_id" || { stopped_id=; return 1; } ;; esac
}
# cloud_resume: start the stopped warm box instead of launching a new one: its disk still holds ~/assets,
# the venvs, sp2.git, the numba cache and uv, so there is no bootstrap and (nearly) no upload. Sets $iid
# $box on success; 1 (none stopped, no capacity, the budget, ssh never came): the caller launches as before; 2: the spot quota is full (the
# stopped box would not start for MaxSpotInstanceCountExceeded / VcpuLimitExceeded): launching another lane box beside it would leave two
# (and, found in the real e2e, a smaller one did launch beside the stopped 8xlarge), so cloud-up fails instead and the batch's give-up sees the quota.
cloud_resume() {
  local ip i started=0
  cloud_find_stopped && [ -n "$stopped_id" ] || return 1
  cloud_budget_ok || return 1
  # (a box stopped a moment ago: its spot request takes a few seconds to turn `disabled`, and until then the start
  # is refused with IncorrectSpotRequestState; launching a new one instead hits the spot vCPU quota)
  for i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21 22 23 24; do  # (~2 min: 2026-10-20 it took over 30 s)
    if aws ec2 start-instances --instance-ids "$stopped_id" >/dev/null 2>"$tmp/launch.err"; then started=1; break; fi
    grep -q IncorrectSpotRequestState "$tmp/launch.err" || break
    sleep "${SP2_CLOUD_START_RETRY:-5}"
  done
  if [ $started = 0 ]; then
    if grep -qE 'MaxSpotInstanceCountExceeded|VcpuLimitExceeded|InstanceLimitExceeded' "$tmp/launch.err"; then
      echo "$tool: could not start $stopped_id ($(tail -1 "$tmp/launch.err")); the spot quota is full: not launching a second lane box" >&2; return 2
    fi
    echo "$tool: could not start $stopped_id ($(tail -1 "$tmp/launch.err")); launching a new box" >&2; return 1
  fi
  local it im; read -r it im <<< "$(cloud_inst_of "$stopped_id")" || :
  ledger_open "$stopped_id" "" "${it:-}" "${im:-spot}"
  aws ec2 wait instance-running --instance-ids "$stopped_id" || return 1
  ip=$(aws ec2 describe-instances --instance-ids "$stopped_id" --query 'Reservations[0].Instances[0].PublicIpAddress' --output text)
  box=ubuntu@$ip  # a new public IP every start; ssh keeps no host keys here
  for i in $(seq 60); do
    ssh_ "$box" true 2>/dev/null && break
    if [ "$i" -ge 60 ]; then
      echo "$tool: ssh to the restarted $ip never came up; stopping it" >&2
      aws ec2 stop-instances --instance-ids "$stopped_id" >/dev/null; ledger_close "$stopped_id"; return 1
    fi
    sleep "${SP2_CLOUD_SSH_POLL:-5}"
  done
  cloud_prep "$box" || { aws ec2 stop-instances --instance-ids "$stopped_id" >/dev/null; ledger_close "$stopped_id"; echo "$tool: $ip failed its start-up prep (tools/cloud-prep.sh): stopped" >&2; return 1; }
  ssh_ "$box" "sh -c $(q "$(cat "$here/cloud-store.sh")") store prune resume" < /dev/null || :  # keep the last 3 asset sets
  cloud_attach_profile "$stopped_id" || :  # (a box from before the S3 store has none)
  iid=$stopped_id
  echo "$tool: restarted $iid $box (the stopped box kept its disk: assets, venvs, caches)" >&2
}
# cloud_prep <user@ip> [prep|check]: the batch box start-up rules (tools/cloud-prep.sh), run at every box start.
cloud_prep() { ssh_ "$1" "sh -s -- ${2:-prep}" < "$here/cloud-prep.sh"; }

# cloud_adopt_resumed: a lane box that cloud_resume started stays (it is the lane, not an instance this script owns and
# terminates): hand it to $lane_id/$lane_ip, clear $iid, and record it for tools/lane.sh.
cloud_adopt_resumed() {
  lane_id=$iid lane_ip=${box#*@} iid=
  cloud_state_set "$lane_id" "$lane_ip"
}
# cloud_lane_or_resume: sets $lane_id/$lane_ip to the running lane box; when there is none but a STOPPED one, it is resumed
# (never a new launch: the stopped persistent spot still counts toward the spot quota, so a new box fails with
# MaxSpotInstanceCountExceeded; 2026-10-20 that failed 20 jobs in 10 s). One caller resumes at a time under
# $CLOUD_STATE/resume.lock; the others wait for it and find the box up. Returns 1 when AWS did not answer. Nothing running
# and nothing stopped: $lane_id and $stopped_id stay empty (the caller may launch). A stopped box that would not start:
# $lane_id empty, $stopped_id set (the caller does NOT launch).
cloud_resume_lock() {  # one starter (resume, resize, replace) at a time; cloud_cleanup frees it if the caller dies holding it
  local d=$CLOUD_STATE/resume.lock
  until mkdir "$d" 2>/dev/null; do
    [ "$(mtime_age "$d")" -lt 600 ] || { rmdir "$d" 2>/dev/null || :; continue; }
    sleep "${SP2_CLOUD_LOCK_POLL:-2}"
  done
  resume_lock=$d
}
cloud_resume_unlock() { [ -z "${resume_lock:-}" ] || rmdir "$resume_lock" 2>/dev/null || :; resume_lock=; }
cloud_lane_or_resume() {
  cloud_find_lane || return 1
  [ -z "$lane_id" ] || return 0
  cloud_resume_lock
  cloud_find_lane || { cloud_resume_unlock; return 1; }
  if [ -z "$lane_id" ]; then
    stopped_id=
    if cloud_resume; then cloud_adopt_resumed; fi
  fi
  cloud_resume_unlock
  return 0
}

# cloud_attach_profile <ip|iid>: the box reads and writes the artifact bucket as the instance profile $CLOUD_PROFILE
# (tools/cloud-infra.sh); a box launched before it existed has none. Attached to a running instance, no reboot.
cloud_attach_profile() {
  local f=Name=ip-address id=$1 cur
  case $1 in i-*) f=Name=instance-id ;; esac
  id=$(aws ec2 describe-instances --filters "$f,Values=$1" Name=tag:sp2,Values=1 --query 'Reservations[].Instances[].InstanceId' --output text | head -1) || return 1
  [ -n "$id" ] || return 1
  cur=$(aws ec2 describe-iam-instance-profile-associations --filters Name=instance-id,Values="$id" Name=state,Values=associated,associating \
    --query 'IamInstanceProfileAssociations[0].IamInstanceProfile.Arn' --output text) || return 1
  case $cur in *"/$CLOUD_PROFILE") return 0 ;; esac
  aws ec2 associate-iam-instance-profile --instance-id "$id" --iam-instance-profile "Name=$CLOUD_PROFILE" >/dev/null || return 1
  echo "${tool:-cloud}: attached instance profile $CLOUD_PROFILE to $id (credentials appear within ~30 s)" >&2
  sleep "${SP2_CLOUD_PROFILE_WAIT:-20}"
}

# cloud_door_open: 0 when this caller's /32 is in the security group's port-22 rules, 1 when it is not, 2 when that could not be told.
cloud_door_open() {
  local ip rules
  ip=$(curl -fsS --max-time 5 https://checkip.amazonaws.com) || return 2  # (not through a pipe: a failing curl must not look like an empty IP)
  ip=$(printf '%s' "$ip" | tr -d '[:space:]'); [ -n "$ip" ] || return 2
  rules=$(aws ec2 describe-security-groups --group-ids "$CLOUD_SG" \
    --query 'SecurityGroups[0].IpPermissions[?FromPort==`22`].IpRanges[].CidrIp' --output text) || return 2
  case " $(printf '%s' "$rules" | tr '\t\n' '  ') " in *" $ip/32 "*) return 0 ;; esac
  return 1
}
# cloud_open_door: SSH from this caller's /32 only. Sets $cidr. With no box up, the rules of
# earlier callers (a home IP that moved, a lane that idled out) go first.
cloud_open_door() {
  _ip=$(curl -fsS --max-time 10 https://checkip.amazonaws.com | tr -d '[:space:]') || return 1
  cidr=$_ip/32
  if [ -z "$(cloud_running | tr -d '[:space:]')" ]; then
    for c in $(aws ec2 describe-security-groups --group-ids "$CLOUD_SG" \
        --query 'SecurityGroups[0].IpPermissions[?FromPort==`22`].IpRanges[].CidrIp' --output text); do
      aws ec2 revoke-security-group-ingress --group-id "$CLOUD_SG" --protocol tcp --port 22 --cidr "$c" >/dev/null
    done
  fi
  aws ec2 authorize-security-group-ingress --group-id "$CLOUD_SG" --protocol tcp --port 22 --cidr "$cidr" \
    >/dev/null 2>"${tmp:-${TMPDIR:-/tmp}}/door.err" || grep -q Duplicate "${tmp:-${TMPDIR:-/tmp}}/door.err" || { cat "${tmp:-${TMPDIR:-/tmp}}/door.err" >&2; return 1; }
}
# cloud_close_door: take the /32 away unless a box is still up (the lane shares the rule).
cloud_close_door() {
  [ -n "${cidr:-}" ] || return 0
  [ -z "$(cloud_running | tr -d '[:space:]')" ] || return 0
  aws ec2 revoke-security-group-ingress --group-id "$CLOUD_SG" --protocol tcp --port 22 --cidr "$cidr" >/dev/null
}

# cloud_userdata <file> <max-min> <idle-min>: the box's own clocks as systemd units, so they survive a stop
# and start (user-data runs once per instance; `systemd-run` units and a pending `shutdown +N` do not):
# sp2-cap = `shutdown -h +MAX` at every boot (counts from each start; a batch lease re-arms it: tools/cloud-job.sh lease), and with idle-min > 0
# sp2-idle = the idle watchdog (tools/cloud-idle.sh). A shutdown STOPS a lane box (its disk, with ~/assets,
# the venvs and caches, stays) and terminates a oneshot one: --instance-initiated-shutdown-behavior.
cloud_userdata() {
  {
    printf '#!/bin/sh\necho %s > /etc/sp2-max-min\necho %s > /etc/sp2-idle-min\n' "$2" "$3"
    printf "cat > /etc/systemd/system/sp2-cap.service <<'SP2_EOF'\n[Unit]\nDescription=sp2 hard cap\n[Service]\nType=oneshot\nRemainAfterExit=yes\nExecStart=/bin/sh -c 'shutdown -h +\$(cat /etc/sp2-max-min)'\n[Install]\nWantedBy=multi-user.target\nSP2_EOF\n"
    echo 'systemctl daemon-reload; systemctl enable --now sp2-cap.service'
    if [ "$3" -gt 0 ]; then
      echo "cat > /usr/local/bin/sp2-idle.sh <<'SP2_EOF'"; cat "$here/cloud-idle.sh"; echo SP2_EOF
      printf "cat > /etc/systemd/system/sp2-idle.service <<'SP2_EOF'\n[Unit]\nDescription=sp2 idle watchdog\n[Service]\nExecStart=/bin/sh /usr/local/bin/sp2-idle.sh\n[Install]\nWantedBy=multi-user.target\nSP2_EOF\n"
      echo 'systemctl daemon-reload; systemctl enable --now sp2-idle.service'
    fi
  } > "$1"
}

# cloud_launch <spot|od> <type> <role: lane|oneshot> <user-data file> <label> [--dry-run]: the
# instance id (or, dry, the aws error text: DryRunOperation = the spec is accepted).
cloud_launch() {
  local m=$1 t=$2 role=$3 ud=$4 label=$5; shift 5
  local tags="{Key=sp2,Value=1},{Key=sp2-role,Value=$role},{Key=Name,Value=sp2-cloud-$label}"
  local spec=("ResourceType=instance,Tags=[$tags]" "ResourceType=volume,Tags=[$tags]") market=()
  local behavior=terminate stype=one-time
  # A lane box STOPS (idle, hard cap, a spot interruption) and keeps its disk; a stopped spot instance needs a
  # persistent request (one-time cannot be stopped). A oneshot box is terminated.
  [ "$role" != lane ] || { behavior=stop; stype=persistent; }
  if [ "$m" = spot ]; then
    spec+=("ResourceType=spot-instances-request,Tags=[$tags]")
    market=(--instance-market-options "MarketType=spot,SpotOptions={SpotInstanceType=$stype,InstanceInterruptionBehavior=$behavior}")
  fi
  # one --tag-specifications with every spec after it: a repeated flag keeps only the LAST (the spot request), leaving the instance untagged
  local tspec=(--tag-specifications "${spec[@]}")
  aws ec2 run-instances "$@" --image-id "${CLOUD_AMI_CACHE:-$CLOUD_AMI}" --instance-type "$t" --key-name "$CLOUD_KEY_NAME" \
    --security-group-ids "$CLOUD_SG" --count 1 --instance-initiated-shutdown-behavior "$behavior" \
    --iam-instance-profile "Name=$CLOUD_PROFILE" \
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
  mode=$1 _t=$2 resumed=0
  cloud_budget_ok || return 1
  cloud_userdata "$tmp/user-data" "$4" "$5"
  if ! iid=$(cloud_launch "$mode" "$_t" "$3" "$tmp/user-data" "$6" 2>"$tmp/launch.err"); then
    # the spot quota is full: the culprit is usually our own stopped lane box (a persistent spot request that still counts).
    # Start that one instead (it keeps its disk, so there is no bootstrap); $resumed=1: the caller treats it as the lane.
    if grep -q MaxSpotInstanceCountExceeded "$tmp/launch.err"; then
      cp "$tmp/launch.err" "$tmp/launch.first"
      echo "$tool: spot quota full (MaxSpotInstanceCountExceeded); starting the stopped lane box instead of a new one" >&2
      iid=; if cloud_resume; then resumed=1; return 0; fi
      iid=; cp "$tmp/launch.first" "$tmp/launch.err"
    fi
    if [ "$mode" = spot ] && [ "$7" = 1 ]; then
      echo "$tool: no spot $_t ($(tail -1 "$tmp/launch.err")); on demand $CLOUD_OD_TYPE" >&2
      mode=od _t=$CLOUD_OD_TYPE
      iid=$(cloud_launch od "$_t" "$3" "$tmp/user-data" "$6") || { iid=; return 1; }
    else cat "$tmp/launch.err" >&2; iid=; return 1; fi
  fi
  ledger_open "$iid" "" "$_t" "$mode"  # (an on-demand box is booked at the on-demand rate)
  echo "$tool: $mode $_t $iid, hard cap $4 min, idle $5 min" >&2
  aws ec2 wait instance-running --instance-ids "$iid"
  ip=$(aws ec2 describe-instances --instance-ids "$iid" --query 'Reservations[0].Instances[0].PublicIpAddress' --output text)
  box=ubuntu@$ip
  for i in $(seq 60); do ssh_ "$box" true 2>/dev/null && break; [ "$i" -lt 60 ] || { echo "$tool: ssh to $ip never came up" >&2; return 1; }; sleep 5; done
  ssh_ "$box" "NODE_VERSION=$(node --version) sh -s" < "$here/cloud-boot.sh" || return 1
  cloud_prep "$box" || { echo "$tool: the new box failed its start-up prep (tools/cloud-prep.sh); the trap terminates it" >&2; return 1; }
}

# cloud_cleanup: the EXIT trap. A job on a box that goes on is finished (stopped, removed); an
# instance this script owns is terminated first of all (the money), then the door closes and
# the local scratch goes. A step that fails says so; tools/cloud-gc.sh sweeps what it left,
# and the box's own `shutdown -h +MAX` ends it in the end anyway.
cloud_cleanup() {
  trap '' INT TERM
  [ -z "${gate_mark:-}" ] || rm -f "$gate_mark"
  [ -z "${resume_lock:-}" ] || rmdir "$resume_lock" 2>/dev/null || :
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
