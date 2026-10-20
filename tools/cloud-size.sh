#!/bin/bash
# The lane box's size follows the queue (tools/cloud-batch.sh asks before it boots one). Sourced for the functions, or:
#   bash tools/cloud-size.sh pick <slot·min> <widest n> <longest est min>   the instance type for a queue (reasons on stderr); 1: none fits
#   bash tools/cloud-size.sh quota [spot|od]    the Standard spot (L-34B43A08) / on-demand (L-1216C47A) vCPU quota, read live
#   bash tools/cloud-size.sh rate <type>        $/h of a box of that type (tools/cloud-prices.tsv)
#   bash tools/cloud-size.sh table              the sizes, their vCPUs, RAM and rates
#
# The rule: the smallest size whose estimated wall for the whole queue is <= SP2_BATCH_TARGET_MIN (60) minutes, where
# wall = max(longest job, slot·min / slots) and slots = 1.25 x vCPU (what the scheduler hands out), among the sizes that
#   - are not above the quota read just now (a launch above it only fails after the money has been spent on the wait),
#   - have at least as many vCPUs as the widest job (a job wider than its box can never run in parallel with anything),
#   - cost at most the rest of today's budget for SP2_SIZE_MIN_RUN (15) minutes at their own rate (CLOUD_DAY_BUDGET).
# No size meets the target: the largest that is allowed (the queue is long; a bigger box costs the same per vCPU-hour).
# A stopped box of another size is a separate question: cloud_fit_stopped (tools/cloud-lib.sh).
if [ -z "${BASH_SOURCE[0]:-}" ] || [ "${BASH_SOURCE[0]}" = "$0" ]; then set -eu; fi
size_here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$size_here/cloud.env"
. "$size_here/cloud-state.sh"

size_quota() {  # size_quota [spot|od]: the vCPU quota (an integer); 1 when AWS would not say
  local code=L-34B43A08 v
  [ "${1:-spot}" != od ] || code=L-1216C47A
  v=$(AWS_DEFAULT_REGION=$CLOUD_REGION AWS_PAGER="" aws service-quotas get-service-quota --service-code ec2 --quota-code "$code" \
    --query Quota.Value --output text 2>/dev/null) || return 1
  case $v in ''|None|*[!0-9.]*) return 1 ;; esac
  printf '%.0f\n' "$v"
}

size_pick() {  # size_pick <slot·min> <widest n> <longest est min>: the type, and why on stderr
  local w=${1:?} n=${2:?} e=${3:?} quota=0 spent left target=${SP2_BATCH_TARGET_MIN:-60} minrun=${SP2_SIZE_MIN_RUN:-15}
  quota=$(size_quota spot) || { echo "size: could not read the spot vCPU quota; not sizing the box" >&2; return 1; }
  spent=$(cloud_spent); left=$(awk -v b="$CLOUD_DAY_BUDGET" -v s="$spent" 'BEGIN { print b - s }')
  awk -F'\t' -v w="$w" -v n="$n" -v e="$e" -v q="$quota" -v left="$left" -v target="$target" -v minrun="$minrun" -v fixed="$CLOUD_FIXED_H" '
    function rate(v, r) { return v * r + fixed }
    !/^#/ && NF >= 4 {
      v = $2; r = $4
      if (v > q) { why = why sprintf("  %s: above the quota %d\n", $1, q); next }
      if (v < n) { why = why sprintf("  %s: narrower than the widest job (n=%d)\n", $1, n); next }
      if (rate(v, r) * minrun / 60 > left) { why = why sprintf("  %s: %d min at $%.2f/h is more than the $%.2f left today\n", $1, minrun, rate(v, r), left); next }
      t = w / (v * 1.25); if (t < e) t = e
      last = $1; lv = v; lt = t
      if (!pick && t <= target) { pick = $1; pv = v; pt = t }
    }
    END {
      if (!pick) { pick = last; pv = lv; pt = lt }
      printf "%s", why > "/dev/stderr"
      if (!pick) { print "size: no size is allowed (widest job n=" n ", quota " q ", $" left " left)" > "/dev/stderr"; exit 1 }
      printf "size: %s (%d vCPU) for %d slot·min, widest n=%d, longest %d min: ~%.0f min%s (quota %d)\n", pick, pv, w, n, e, pt, (pt > target ? ", over the " target " min target: the largest allowed" : ""), q > "/dev/stderr"
      print pick }' "$CLOUD_PRICES"
}

if [ -n "${BASH_SOURCE[0]:-}" ] && [ "${BASH_SOURCE[0]}" = "$0" ]; then
  case "${1:-}" in
    pick) shift; size_pick "$@" ;;
    quota) size_quota "${2:-spot}" ;;
    rate) cloud_rate_of "${2:?usage: cloud-size.sh rate <type> [spot|od]}" "${3:-spot}" ;;
    table) grep -v '^#' "$CLOUD_PRICES" | while IFS=$'\t' read -r t v m _; do printf '%-14s %3d vCPU %4d GB  spot $%s/h  on-demand $%s/h\n' "$t" "$v" "$m" "$(cloud_rate_of "$t")" "$(cloud_rate_of "$t" od)"; done ;;
    *) echo "usage: bash tools/cloud-size.sh pick <slot·min> <widest n> <longest est min> | quota [spot|od] | rate <type> [spot|od] | table" >&2; exit 2 ;;
  esac
fi
