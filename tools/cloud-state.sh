# Sourced by tools/cloud-lib.sh (bash). The caller-side record of the warm box, so
# tools/lane.sh finds it without asking AWS, and the day's spend estimate.
#   $CLOUD_STATE/lane      "<iid> <ip>": the warm box this machine knows (cloud-up writes it; else discovery)
#   $CLOUD_STATE/alive     touched at each successful liveness check (mtime = last seen up; the 30 s cache)
#   $CLOUD_STATE/down      touched when the box was not there (negative cache, 30 s)
#   $CLOUD_STATE/ledger    "<iid> <start epoch> <end epoch|0> <last seen alive epoch>", one RUNNING interval a line
#                          (a box that stops and starts again gets a line a start: only running time bills)
CLOUD_STATE=${SP2_CLOUD_STATE:-$HOME/.cache/sp2-cloud}
CLOUD_RATE=${CLOUD_RATE:-0.673}      # $/h: spot c8g.8xlarge ~0.66 + EBS and IPv4 ~0.013
CLOUD_DAY_BUDGET=${CLOUD_DAY_BUDGET:-10}  # $ a day (user, 10-20: 5 → 10, every cent at full load)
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
ledger_open() {  # ledger_open <iid> [start epoch]: a box began costing money
  lockf -k -t 10 "$CLOUD_STATE/ledger.lock" sh -c 'awk -v i="$1" '"'"'$1 == i && $3 == 0 { f = 1 } END { exit !f }'"'"' "$4" 2>/dev/null || echo "$1 $2 0 $3" >> "$4"' \
    sh "$1" "${2:-$(date +%s)}" "$(date +%s)" "$CLOUD_STATE/ledger"
}
ledger_seen() { ledger_edit "$1" seen; }
ledger_close() { ledger_edit "$1" close "${2:-0}"; }  # now, or the epoch it was last seen alive

# cloud_spent: today's (from local midnight) estimated dollars. An open entry counts to now.
cloud_spent() {
  local mid; mid=$(perl -MPOSIX -e '@t = localtime; print mktime(0, 0, 0, @t[3, 4, 5])')
  [ -f "$CLOUD_STATE/ledger" ] || { echo 0.00; return; }
  awk -v m="$mid" -v n="$(date +%s)" -v r="$CLOUD_RATE" -v d="$CLOUD_EBS_DAY" \
    '{ s = ($2 > m) ? $2 : m; e = ($3 > 0) ? $3 : n; if (e > s) t += e - s; k = 1 } END { printf "%.2f", t / 3600 * r + k * d }' "$CLOUD_STATE/ledger"
}
# cloud_budget_ok: refuse (return 1) to start a box once today's estimate has reached the budget.
cloud_budget_ok() {
  local s; s=$(cloud_spent)
  if awk -v s="$s" -v b="$CLOUD_DAY_BUDGET" 'BEGIN { exit !(s >= b) }'; then
    echo "${tool:-cloud}: refused: today's estimated spend \$$s has reached the \$$CLOUD_DAY_BUDGET budget (CLOUD_DAY_BUDGET; ledger $CLOUD_STATE/ledger)" >&2
    return 1
  fi
}
# cloud_state_set <iid> <ip> [launch epoch]: remember the warm box and open its ledger line.
cloud_state_set() {
  echo "$1 $2" > "$CLOUD_STATE/lane"; rm -f "$CLOUD_STATE/down"; : > "$CLOUD_STATE/alive"
  ledger_open "$1" "${3:-}"; ledger_seen "$1"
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
