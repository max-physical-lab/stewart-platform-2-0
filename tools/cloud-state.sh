# Sourced by tools/cloud-lib.sh (bash). The caller-side record of the warm box, so
# tools/lane.sh finds it without asking AWS, and the spend estimate against the budget.
#   $CLOUD_STATE/lane      "<iid> <ip>": the warm box this machine knows (cloud-up writes it; else discovery)
#   $CLOUD_STATE/alive     touched at each successful liveness check (mtime = last seen up; the 30 s cache)
#   $CLOUD_STATE/down      touched when the box was not there (negative cache, 30 s)
#   $CLOUD_STATE/ledger    "<iid> <start epoch> <end epoch|0> <last seen alive epoch> [<$/h>]", one RUNNING interval a line
#                          (a box that stops and starts again gets a line a start: only running time bills; the rate is that
#                          box's own, from the price table, CLOUD_RATE when the line has none)
#   $CLOUD_STATE/{type,vcpu,mem}  the lane box's instance type, vCPUs and GB RAM (cloud_record_shape: the size varies with the queue)
#   $CLOUD_STATE/budget    "<cap $> <since epoch>": the manual budget (tools/cloud-budget.sh): the spend since <since> may not pass <cap>
CLOUD_STATE=${SP2_CLOUD_STATE:-$HOME/.cache/sp2-cloud}
CLOUD_RATE=${CLOUD_RATE:-0.673}      # $/h of a box whose type the price table does not know: spot c8g.8xlarge ~0.66 + EBS and IPv4 ~0.013
CLOUD_FIXED_H=${CLOUD_FIXED_H:-0.013}  # $/h per box whatever its size: the root disk and the public IPv4
CLOUD_PRICES=${CLOUD_PRICES:-$(dirname "${BASH_SOURCE[0]}")/cloud-prices.tsv}
# The budget is a MANUAL cap, not a daily one (user 2026-10-20: no daily reset; the user raises it by hand, first $30): the estimated
# spend since the budget's start may not pass the cap. CLOUD_CAP / CLOUD_CAP_SINCE override the file (tests); with no start set
# (no file, no override) the spend is today's (from local midnight), what the old daily budget counted: never the whole ledger,
# whose first line may be any age (a test's 1970 line once read as $3734 of disk).
read -r _cap _since _ 2>/dev/null < "$CLOUD_STATE/budget" || :
CLOUD_CAP=${CLOUD_CAP:-${_cap:-30}}
CLOUD_CAP_SINCE=${CLOUD_CAP_SINCE:-${_since:-0}}
unset _cap _since
CLOUD_EBS_DAY=${CLOUD_EBS_DAY:-0.18}  # $/day: the stopped warm box's disk (~58 GB x $0.096/GB-month), a flat line
mkdir -p "$CLOUD_STATE" 2>/dev/null || :

. "$(dirname "${BASH_SOURCE[0]}")/plat.sh"
mtime_of() { plat_mtime "$1"; }  # BSD stat -f is a filesystem report on Linux: plat.sh knows which is which
mtime_age() { [ -e "$1" ] || { echo 999999; return; }; echo $(( $(date +%s) - $(mtime_of "$1") )); }

# The ledger is read-modify-written under lockf: every forwarded job beats a heartbeat into it.
ledger_edit() {  # ledger_edit <iid> <seen|close> [end epoch]
  [ -f "$CLOUD_STATE/ledger" ] || return 0
  lockf -k -t 10 "$CLOUD_STATE/ledger.lock" sh -c 'awk -v i="$1" -v n="$2" -v e="$3" -v what="$4" \
    '"'"'$1 == i && $3 == 0 { if (what == "seen") $4 = n; else $3 = (e > 0 ? e : n) } { print }'"'"' "$5" \
    > "$5.$$" && mv "$5.$$" "$5"' sh "$1" "$(date +%s)" "${3:-0}" "$2" "$CLOUD_STATE/ledger"
}
ledger_open() {  # ledger_open <iid> [start epoch] [instance type] [spot|od]: a box began costing money, at its own rate
  local rate; rate=$(cloud_rate_of "${3:-}" "${4:-spot}" 2>/dev/null) || rate=
  lockf -k -t 10 "$CLOUD_STATE/ledger.lock" sh -c 'awk -v i="$1" '"'"'$1 == i && $3 == 0 { f = 1 } END { exit !f }'"'"' "$4" 2>/dev/null || echo "$1 $2 0 $3${5:+ $5}" >> "$4"' \
    sh "$1" "${2:-$(date +%s)}" "$(date +%s)" "$CLOUD_STATE/ledger" "$rate"
}
# The price table (tools/cloud-prices.tsv): one row a size. cloud_price_row <type> → "<vCPU> <GB> <spot $/vCPU-h> <on-demand $/vCPU-h>", 1 when not listed.
cloud_price_row() { awk -F'\t' -v t="$1" '!/^#/ && $1 == t { print $2, $3, $4, $5; f = 1 } END { exit !f }' "$CLOUD_PRICES"; }
cloud_shape_of() {  # cloud_shape_of <type> → "<vCPU> <GB>": from the table, else from AWS (describe-instance-types, cached in $CLOUD_STATE/shape-<type>)
  local t=${1:-} v m c
  [ -n "$t" ] || return 1
  read -r v m _ <<< "$(cloud_price_row "$t")" || :
  if [ -z "$v" ]; then
    c=$CLOUD_STATE/shape-$t
    if [ ! -s "$c" ]; then
      aws ec2 describe-instance-types --instance-types "$t" --query 'InstanceTypes[0].[VCpuInfo.DefaultVCpus,MemoryInfo.SizeInMiB]' --output text 2>/dev/null \
        | awk 'NF >= 2 && $1 ~ /^[0-9]+$/ { printf "%d %d\n", $1, $2 / 1024 }' > "$c.new" || :
      if [ -s "$c.new" ]; then mv "$c.new" "$c"; else rm -f "$c.new"; return 1; fi
    fi
    read -r v m < "$c"
  fi
  echo "$v $m"
}
cloud_rate_of() {  # cloud_rate_of [type] [spot|od] → the box's $/h: vCPUs x the per-vCPU rate + the fixed disk and IPv4 line. Never an under-count:
  # a type the table lacks is priced by its vCPUs at the table's dearest per-vCPU rate, and with no vCPUs known as the biggest listed size
  local t=${1:-} mode=${2:-spot} v m s o r
  read -r v m s o <<< "$(cloud_price_row "$t")" || :
  if [ -z "$v" ]; then
    read -r v m <<< "$(cloud_shape_of "$t")" || :
    read -r s o <<< "$(awk -F'\t' '!/^#/ && NF >= 5 { if ($4 > s) s = $4; if ($5 > o) o = $5 } END { print s, o }' "$CLOUD_PRICES" 2>/dev/null)" || :
    [ -n "${v:-}" ] || v=$(awk -F'\t' '!/^#/ && $2 > v { v = $2 } END { print v }' "$CLOUD_PRICES" 2>/dev/null)
  fi
  r=${s:-}; [ "$mode" != od ] || r=${o:-}
  [ -n "${v:-}" ] && [ -n "$r" ] || { echo "$CLOUD_RATE"; return 0; }
  awk -v v="$v" -v r="$r" -v f="$CLOUD_FIXED_H" 'BEGIN { printf "%.4f\n", v * r + f }'
}
# cloud_record_shape <type>: remember the lane box's type, vCPUs and memory for the callers that size by it (cloud-batch's slots).
cloud_record_shape() {
  local v m; read -r v m <<< "$(cloud_shape_of "${1:-}")" || return 1
  [ -n "$v" ] || return 1
  echo "$1" > "$CLOUD_STATE/type"; echo "$v" > "$CLOUD_STATE/vcpu"; echo "$m" > "$CLOUD_STATE/mem"
}
ledger_seen() { ledger_edit "$1" seen; }
ledger_close() { ledger_edit "$1" close "${2:-0}"; }  # now, or the epoch it was last seen alive

# cloud_spent: the estimated dollars since the budget's start (CLOUD_CAP_SINCE; none set: local midnight). An open entry counts to now; the stopped
# box's disk is a flat CLOUD_EBS_DAY a day from that start (or the ledger's first line, if later).
cloud_spent() {
  local m=$CLOUD_CAP_SINCE
  [ -f "$CLOUD_STATE/ledger" ] || { echo 0.00; return; }
  [ "$m" -gt 0 ] 2>/dev/null || m=$(perl -MPOSIX -e '@t = localtime; print mktime(0, 0, 0, @t[3, 4, 5])')
  awk -v m="$m" -v n="$(date +%s)" -v r="$CLOUD_RATE" -v d="$CLOUD_EBS_DAY" \
    '{ s = ($2 > m) ? $2 : m; e = ($3 > 0) ? $3 : n; if (e > s) t += (e - s) / 3600 * (NF >= 5 ? $5 : r); if (!f || $2 < f) f = $2 }
     END { if (f < m) f = m; printf "%.2f", t + ((f && n > f) ? (n - f) / 86400 * d : 0) }' "$CLOUD_STATE/ledger"
}
# cloud_budget_ok: refuse (return 1) to start a box once the estimate has reached the cap (tools/cloud-budget.sh raises it).
cloud_budget_ok() {
  local s; s=$(cloud_spent)
  if awk -v s="$s" -v b="$CLOUD_CAP" 'BEGIN { exit !(s >= b) }'; then
    echo "${tool:-cloud}: refused: the estimated spend \$$s has reached the \$$CLOUD_CAP budget (raise it: sh tools/cloud-budget.sh set <\$>; ledger $CLOUD_STATE/ledger)" >&2
    return 1
  fi
}
# A test gate's memory per process, learned from the gates' own runs (2026-10-20: gates declared 52-55 GB each from the default
# 2-3.4 GB a process while their measured peaks were 2.4-10 GB, one 36; four of them held 180 GB of a 62 GB box and the batch
# kept the opportunistic jobs out). $CLOUD_STATE/gate-mem: "<epoch> <peak GB> <processes>" a gate, the last 40 kept.
gate_mem_learn() {  # gate_mem_learn <log>: the log's `@@SP2 peak_gb=<GB> p=<n>` (tools/cloud-job.sh) into the table
  local line g n
  line=$(grep -o '@@SP2 peak_gb=[0-9.]* p=[0-9]*' "$1" 2>/dev/null | tail -1) || return 0
  g=${line#*peak_gb=}; g=${g%% *}; n=${line##*p=}
  case "$g$n" in ''|*[!0-9.]*) return 0 ;; esac
  [ "$n" -gt 0 ] || return 0
  { tail -n 39 "$CLOUD_STATE/gate-mem" 2>/dev/null; echo "$(date +%s) $g $n"; } > "$CLOUD_STATE/gate-mem.$$" && mv -f "$CLOUD_STATE/gate-mem.$$" "$CLOUD_STATE/gate-mem"
}
gate_mem_gb() {  # the median GB a process of the learned gates (fails with fewer than 3): a gate whose run takes more is
  # covered by the measured low-water stop and the opportunistic jobs' OOM score, not by a reservation every gate pays
  awk 'NF >= 3 && $3 > 0 { v[n++] = $2 / $3 } END { if (n < 3) exit 1
    for (i = 1; i < n; i++) for (j = i; j > 0 && v[j - 1] > v[j]; j--) { t = v[j]; v[j] = v[j - 1]; v[j - 1] = t }
    printf "%.2f\n", (n % 2) ? v[int(n / 2)] : (v[n / 2 - 1] + v[n / 2]) / 2 }' "$CLOUD_STATE/gate-mem" 2>/dev/null
}
# cloud_state_set <iid> <ip> [launch epoch]: remember the warm box and open its ledger line.
cloud_state_set() {
  local t m; read -r t m <<< "$(cloud_inst_of "$1" 2>/dev/null)" || :
  echo "$1 $2" > "$CLOUD_STATE/lane"; rm -f "$CLOUD_STATE/down"; : > "$CLOUD_STATE/alive"
  ledger_open "$1" "${3:-}" "${t:-}" "${m:-spot}"; ledger_seen "$1"
  cloud_record_shape "${t:-}" 2>/dev/null || :
}
iso_epoch() {  # 2026-10-19T08:12:34.000Z / …+00:00 (UTC) → epoch
  local t=${1%%[.+Z]*}
  date -u -j -f %Y-%m-%dT%H:%M:%S "$t" +%s 2>/dev/null || date -u -d "$t" +%s 2>/dev/null || date +%s
}
# cloud_state_clear: the box is gone. Its ledger line ends at the last time seen up plus the idle
# stop (the box ran that long after its last ssh session; at most now). `alive` is touched at a
# job's start and end and every minute between (tools/lane-remote.sh), so that is the last session's end.
cloud_state_clear() {
  local i seen end now; i=$(cut -d' ' -f1 "$CLOUD_STATE/lane" 2>/dev/null) || :
  if [ -n "$i" ]; then
    seen=$(awk -v i="$i" '$1 == i && $3 == 0 { print $4 }' "$CLOUD_STATE/ledger" 2>/dev/null | head -1)
    seen=${seen:-0}; end=$(mtime_of "$CLOUD_STATE/alive"); [ "$end" -ge "$seen" ] || end=$seen
    now=$(date +%s); end=$((end + ${CLOUD_IDLE_MIN:-5} * 60)); [ "$end" -le "$now" ] || end=$now
    ledger_close "$i" "$end"
  fi
  rm -f "$CLOUD_STATE/lane" "$CLOUD_STATE/alive"
}
