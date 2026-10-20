# Sourced by tools/cloud-lib.sh: a lane box's instance type, and fitting a STOPPED one to the size tools/cloud-size.sh picked.
# Expects cloud_find_stopped (cloud-lib.sh), cloud_price_row (cloud-state.sh), $tool and $tmp from the caller.
# cloud_type_of <iid>: its instance type ("" when AWS would not say)
cloud_type_of() {
  aws ec2 describe-instances --instance-ids "$1" --query 'Reservations[0].Instances[0].InstanceType' --output text 2>/dev/null | grep -v '^None$' || :
}
# cloud_fit_stopped <type>: a STOPPED lane box smaller than <type> becomes <type> before it starts (tools/cloud-size.sh: the box follows
# the queue). In place when AWS allows it (modify-instance-attribute on a stopped instance: the disk, with ~/assets, the venvs and the
# caches, stays); a persistent spot instance may refuse, and then the box is replaced: its spot request is cancelled (or it would
# relaunch the old size), it is terminated and $stopped_id is cleared so the caller launches the right size (a bootstrap, no cache).
# Never smaller (a stopped box that is big enough is kept: a resize is a risk, and the cost per vCPU-hour is the same), never above
# the vCPU quota. 0 whatever was done; 1 only when AWS did not answer.
cloud_fit_stopped() {
  local want=$1 cur req wv cv quota
  cloud_find_stopped || return 1
  [ -n "$stopped_id" ] || return 0
  cur=$(cloud_type_of "$stopped_id")
  [ -n "$cur" ] && [ "$cur" != "$want" ] || return 0
  wv=$(cloud_price_row "$want" | cut -d' ' -f1) || return 0
  cv=$(cloud_price_row "$cur" | cut -d' ' -f1) || cv=0
  [ "$wv" -gt "${cv:-0}" ] || return 0
  quota=$(AWS_PAGER="" aws service-quotas get-service-quota --service-code ec2 --quota-code L-34B43A08 --query Quota.Value --output text 2>/dev/null) || quota=
  case ${quota%.*} in ''|*[!0-9]*) echo "$tool: spot vCPU quota unknown; keeping the stopped $cur" >&2; return 0 ;; esac
  [ "$wv" -le "${quota%.*}" ] || { echo "$tool: $want ($wv vCPU) is above the spot quota ${quota%.*}; keeping the stopped $cur" >&2; return 0; }
  if aws ec2 modify-instance-attribute --instance-id "$stopped_id" --instance-type "Value=$want" 2>"$tmp/resize.err"; then
    echo "$tool: the stopped box $stopped_id is $want now (was $cur; its disk and caches stay)" >&2; return 0
  fi
  echo "$tool: $stopped_id ($cur) cannot become $want ($(tail -1 "$tmp/resize.err")); replacing it" >&2
  req=$(aws ec2 describe-instances --instance-ids "$stopped_id" --query 'Reservations[0].Instances[0].SpotInstanceRequestId' --output text 2>/dev/null | grep -v '^None$' || :)
  [ -z "$req" ] || aws ec2 cancel-spot-instance-requests --spot-instance-request-ids "$req" >/dev/null || :
  aws ec2 terminate-instances --instance-ids "$stopped_id" >/dev/null || return 1
  aws ec2 wait instance-terminated --instance-ids "$stopped_id" || :  # (the quota is freed when it is gone)
  stopped_id=
}
