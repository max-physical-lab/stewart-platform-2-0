# Sourced by tools/cloud-state.sh (bash): what the cloud has cost in all, the one number the budget caps (user 2026-10-21: the spend is
# the TOTAL, everything counted, no notion of time: no day, no period, no start).
#   total = billed + tail
#   billed: AWS Cost Explorer's usage (before credits) of the project's services (CLOUD_BILL_SERVICES: compute, EBS and data transfer,
#           the public IPv4s) from the project's first day (CLOUD_BILL_START, UTC days) up to the start of yesterday: Cost Explorer is
#           still filling yesterday in (2026-10-21 03 UTC: 11.3 of 10-20's 23.5 box-hours were there). The S3 bucket is ~77 MB (< $0.01 a month).
#   tail:   the ledger's running intervals from there on at their rate (tools/cloud-prices.tsv), plus the stopped disk (CLOUD_EBS_DAY a day).
#           The ledger is the bill's equal where both are complete: 10-19 ledger 9.33 h, billed 9.338 spot hours at $0.633/h.
# $CLOUD_STATE/billed "<usd> <through epoch> <fetched epoch>", refreshed at most every SP2_BILL_REFRESH_S (6 h) and only for the real
# state dir (a test's SP2_CLOUD_STATE never asks AWS unless SP2_BILL=1). No cache and no AWS: the whole ledger.
CLOUD_BILL_START=${CLOUD_BILL_START:-2026-10-19}
CLOUD_BILL_SERVICES=${CLOUD_BILL_SERVICES:-Amazon Elastic Compute Cloud - Compute,EC2 - Other,Amazon Virtual Private Cloud}

_ledger_cost() {  # _ledger_cost <from epoch> <to epoch>: the ledger's estimate of the running cost inside [from, to)
  awk -v a="$1" -v b="$2" -v n="$(date +%s)" -v r="$CLOUD_RATE" \
    '{ s = ($2 > a) ? $2 : a; e = ($3 > 0) ? $3 : n; if (e > b) e = b; if (e > s) t += (e - s) / 3600 * (NF >= 5 ? $5 : r) }
     END { printf "%.4f", t }' "$CLOUD_STATE/ledger" 2>/dev/null || echo 0
}

cloud_bill_refresh() {  # ask Cost Explorer (us-east-1, ~$0.01 a call) and rewrite $CLOUD_STATE/billed; no answer: the cache stays
  local through start svc filter usd
  through=$(perl -e 'my $t = time; print $t - $t % 86400 - 86400')  # 00:00 UTC yesterday
  start=$(perl -MTime::Local -e '@d = split /-/, $ARGV[0]; print timegm(0, 0, 0, $d[2], $d[1] - 1, $d[0])' "$CLOUD_BILL_START")
  [ "$through" -gt "$start" ] || return 0
  svc=$(printf '%s' "$CLOUD_BILL_SERVICES" | awk -F, '{ for (i = 1; i <= NF; i++) printf "%s\"%s\"", (i > 1 ? "," : ""), $i }')
  filter="{\"And\":[{\"Dimensions\":{\"Key\":\"RECORD_TYPE\",\"Values\":[\"Usage\"]}},{\"Dimensions\":{\"Key\":\"SERVICE\",\"Values\":[$svc]}}]}"
  usd=$(aws ce get-cost-and-usage --region us-east-1 --granularity MONTHLY --metrics UnblendedCost --filter "$filter" \
    --time-period "Start=$CLOUD_BILL_START,End=$(perl -MPOSIX -e 'print strftime(q(%Y-%m-%d), gmtime($ARGV[0]))' "$through")" \
    --query 'ResultsByTime[].Total.UnblendedCost.Amount' --output text 2>/dev/null) || return 1
  [ -n "$usd" ] || return 1
  usd=$(printf '%s\n' "$usd" | awk '{ for (i = 1; i <= NF; i++) s += $i } END { printf "%.4f", s }')
  echo "$usd $through $(date +%s)" > "$CLOUD_STATE/billed.new" && mv "$CLOUD_STATE/billed.new" "$CLOUD_STATE/billed"
}

cloud_spent() {  # the estimated dollars the cloud has cost in all (see the header)
  local usd=0 through=0 tail start
  { [ -n "${SP2_CLOUD_STATE:-}" ] && [ "${SP2_BILL:-0}" != 1 ]; } || [ "$(mtime_age "$CLOUD_STATE/billed")" -lt "${SP2_BILL_REFRESH_S:-21600}" ] \
    || cloud_bill_refresh || :
  read -r usd through _ 2>/dev/null < "$CLOUD_STATE/billed" || { usd=0 through=0; }
  [ -f "$CLOUD_STATE/ledger" ] || { printf '%.2f' "$usd"; return; }
  start=$(perl -MTime::Local -e '@d = split /-/, $ARGV[0]; print timegm(0, 0, 0, $d[2], $d[1] - 1, $d[0])' "$CLOUD_BILL_START")
  if [ "$through" -le 0 ]; then  # no bill: the whole ledger, its disk from its first line; nothing before the project's first day
    through=$(awk 'NR == 1 || $2 < f { f = $2 } END { print f + 0 }' "$CLOUD_STATE/ledger")  # (a test's 1970 line once read as $3734)
    [ "$through" -ge "$start" ] || through=$start
  fi
  tail=$(_ledger_cost "$through" 9999999999)
  awk -v u="$usd" -v t="$tail" -v d="$CLOUD_EBS_DAY" -v a="$through" -v n="$(date +%s)" \
    'BEGIN { printf "%.2f", u + t + ((n > a) ? (n - a) / 86400 * d : 0) }'
}
