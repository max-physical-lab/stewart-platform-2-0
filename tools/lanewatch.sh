#!/bin/sh
# Not jobdesk's memory guard, which SIGSTOPs jobs: this one only demotes QoS.
# sh tools/lanewatch.sh [--continue-stopped] — felix's watchdog for the lanes (the repo copy of ~/tmp/sp2/lanewatch.sh, which ran on felix
# from 2026-11-29 11:11). Demote, never stop: every SP2_LANEWATCH_PERIOD (1) s it reads the real hub's status (GET /api/deploy). The legs
# are energized when the hub says so: its `energized` key, the one predicate (host/tools/deployinfo.py energized: a stopped crank still holds
# power, and a tripped drive counts as running). While the
# legs are energized, or a run is under way, or the daemon does not answer within 1 s (unsafe: it may be stalling), every lane job tree (the processes whose command line holds /tmp/sp2-run-, and their descendants) runs under background QoS
# (`taskpolicy -b -p`, efficiency cores, throttled I/O), pass after pass, so a job started meanwhile is caught. Back to normal (`taskpolicy -B -p`)
# once neither holds. An unreachable daemon is unsafe, and logged once per edge (down, back). Nothing is stopped or held; only QoS changes (except the one-time SIGCONT of --continue-stopped).
# The down line carries curl's exit and clocks of the read that got no answer (no connect: the path to the address; connected, no first byte:
# the hub) and, read at once after it, a control: the connect time to the same address's sshd (SP2_LANEWATCH_CONTROL, port 22): a control that does
# not connect either puts a no-connect on the path, not the hub (#807); the back line, how many reads missed. A pass over the lane jobs (demote or release) runs beside the reads, one at a time: it takes
# 8-13 s on a loaded Mac, and run between reads it left the hub unread that long, which the log showed as the hub's silence (#911).
#
#   --restore            once, and exit: every lane job tree back to normal QoS (taskpolicy -B -p), and the demotion marker removed.
#                        deploy/install.sh --uninstall runs it after the watchdog has stopped, so no job is left throttled with nothing watching.
#   --continue-stopped   once, at start: SIGCONT to the lane jobs (the retired SIGSTOP watcher may have left some stopped). Felix only: on oscar
#                        it would continue real jobs of this Mac, so it is never the default.
# Environment (tests and overrides): SP2_LEGS_STATUS_URL, SP2_ENDPOINTS (the table; default deploy/ops.json),
# SP2_LANEWATCH_PERIOD (1 s), SP2_LANEWATCH_MATCH (the lane jobs' command-line marks, |-separated, default tools/lane-lib.sh's two:
# run.sh's jobs on felix and every job lane.sh queues, whose own shell is named by lane_mark: the CI runner's too),
# SP2_LANEWATCH_CONTROL (the control port of the down line, 22), SP2_LANEWATCH_TICKS (run this many ticks, then exit; default: forever), SP2_LANEWATCH_TASKPOLICY (default /usr/sbin/taskpolicy),
# SP2_LANEWATCH_DIR (default ~/tmp/sp2: the pid file and the log lanewatch.log).
# The status is read with jq (the one JSON reader the deploy scripts use; /opt/homebrew/bin is on the plist's PATH).
#   sh tools/lanewatch.sh            (the persistent run: see deploy/launchd/com.stewart2.lanewatch.plist.in)
#   sh tools/lanewatch.sh --print-url   (the status URL it would read, and nothing else)
#
# The source of the status: the real hub (GET /api/deploy: `energized`, a bool; the hub has no run phase over HTTP, so a run shows only
# through `energized`). An answer without a boolean `energized` is unknown (no session yet), so unsafe. Override: SP2_LEGS_STATUS_URL
# (any URL answering with `energized` as a bool, and optionally `run.phase`).
# A demotion leaves $dir/lanewatch.demoted: a watchdog that starts with one (the previous instance, or a retired ad hoc one) releases the
# jobs at its first safe tick.

set -u
dir=${SP2_LANEWATCH_DIR:-$HOME/tmp/sp2}
# The status URL: service real in deploy/ops.json (the one host table; one entry per line), read once with sed.
ep=${SP2_ENDPOINTS:-$(dirname "$0")/../deploy/ops.json}
# service_url <name> <path>: http://<the service's address>:<its port><path>, both from the one host table (empty when it has none)
service_url() {
  jq -r --arg n "$1" --arg p "$2" '
    (.services[$n].host // "") as $h | (.hosts[$h].ip // "") as $ip | (.services[$n].port // "") as $port
    | if $ip != "" and $port != "" then "http://\($ip):\($port)\($p)" else empty end' "$ep" 2>/dev/null
  return 0
}
url=${SP2_LEGS_STATUS_URL:-$(service_url real /api/deploy)}
case "$url" in "" | http://:* | http://*:/*) echo "lanewatch: no status URL for the real hub in $ep" >&2; exit 2 ;; esac
if [ "${1:-}" = --print-url ]; then echo "$url"; exit 0; fi
period=${SP2_LANEWATCH_PERIOD:-1}
ticks=${SP2_LANEWATCH_TICKS:-}
tp=${SP2_LANEWATCH_TASKPOLICY:-/usr/sbin/taskpolicy}
mkdir -p "$dir"
echo $$ >"$dir/lanewatch.pid"
log() { echo "$(date '+%F %T') $*" | cut -c1-400 >>"$dir/lanewatch.log"; }

# tree: the lane jobs (command line holding $match) and their descendants, from one process table a tick (a pgrep per process walked the
# tree with one full scan each: on a loaded felix beside CI's whole suite, hundreds of processes deep, a tick took past 30 s, 12-01). The
# match goes to awk through the environment, so awk's own command line does not hold it.
. "$(dirname "$0")/lane-lib.sh"  # run_marker: the run worktrees' mark (no jq there: this daemon is a launchd job, and lane-lib needs none)
match=${SP2_LANEWATCH_MATCH:-$run_marker|$lane_mark}
tree() {
  ps -Ao pid=,ppid=,command= 2>/dev/null | M="$match" awk '
    BEGIN { n = split(ENVIRON["M"], mark, "|") }
    { pid[NR] = $1; ppid[NR] = $2; for (k = 1; k <= n; k++) if (mark[k] != "" && index($0, mark[k])) job[$1] = 1 }
    END {
      do { grew = 0; for (i = 1; i <= NR; i++) if (!(pid[i] in job) && (ppid[i] in job)) { job[pid[i]] = 1; grew = 1 } } while (grew)
      for (p in job) print p
    }' | sort -u
}

# energized <json>: 0 when the hub says the legs may hold power (its `energized`: host/tools/deployinfo.py, the one predicate)
energized() { [ "$(printf '%s' "$1" | jq -r '.energized' 2>/dev/null)" = true ]; }
# unsafe <json>: 0 when the legs must not share the CPU with a job: energized, a run under way, no answer (an unreachable daemon is unsafe),
# or an answer whose `energized` is not a bool (the real hub before its session is built: its power is unknown)
unsafe() {
  [ -n "$1" ] || return 0
  printf '%s' "$1" | jq -e '.energized | type == "boolean"' >/dev/null 2>&1 || return 0
  energized "$1" && return 0
  ph=$(printf '%s' "$1" | jq -r '.run.phase // "done"' 2>/dev/null)
  case "$ph" in done | aborted | failed | stopped) return 1 ;; *) return 0 ;; esac
}

# demote [status]: one pass, every lane job tree to background QoS; the first of an unsafe stretch names the status that caused it
demote() {
  count=0
  for p in $(tree); do "$tp" -b -p "$p" 2>/dev/null && count=$((count + 1)); done
  [ $# = 0 ] || log "unsafe: $count lane processes demoted to background QoS (status: ${1:-no answer})" # count first: the 400-char cut eats a long status
}
release() {
  for p in $(tree); do "$tp" -B -p "$p" 2>/dev/null; done
  rm -f "$dir/lanewatch.demoted"
  log "safe: lane jobs back to normal QoS"
}

if [ "${1:-}" = --restore ]; then
  for p in $(tree); do "$tp" -B -p "$p" 2>/dev/null; done
  rm -f "$dir/lanewatch.demoted"
  log "restored: lane jobs back to normal QoS (--restore, at uninstall)"
  exit 0
fi
if [ "${1:-}" = --continue-stopped ]; then
  for p in $(tree); do kill -CONT "$p" 2>/dev/null; done
  log "continued the lane jobs stopped by the retired watcher (once, at start)"
fi
low=0
[ -e "$dir/lanewatch.demoted" ] && low=1  # a previous instance left jobs demoted: the first safe tick releases them
missed=0 # reads with no answer since the down edge; 0 while the daemon answers
nl='
'
n=0
pass= # the pass under way (a child of this shell)
log "status: real hub at $url"
while :; do
  # curl's clocks of this read, on a line after the body; written when there is no answer too
  s=$(curl -s -m 1 -w '\nconnect %{time_connect}s, first byte %{time_starttransfer}s, total %{time_total}s' "$url" 2>/dev/null)
  rc=$?
  clocks=${s##*"$nl"}
  s=${s%"$nl"*}
  # the unreachable edge, logged once each way (down: no answer; up: answering again)
  if [ -z "$s" ]; then
    if [ "$missed" = 0 ]; then
      h=${url#*://}
      h=${h%%[:/]*}
      cport=${SP2_LANEWATCH_CONTROL:-22}
      c=$(curl -s -m 1 -o /dev/null -w '%{time_connect}' "telnet://$h:$cport" 2>/dev/null)
      log "daemon unreachable at $url: unsafe, lane jobs demoted (logged once per edge; curl exit $rc: $clocks; control $h:$cport connect ${c:-?}s)"
    fi
    missed=$((missed + 1))
  elif [ "$missed" -gt 0 ]; then
    log "daemon answering again (reads without an answer: $missed)"
    missed=0
  fi
  # a pass starts only when the last one is done, so a release never races a demotion; the read after it decides the next
  if [ -z "$pass" ] || ! kill -0 "$pass" 2>/dev/null; then
    if unsafe "$s"; then
      : >"$dir/lanewatch.demoted" # before the pass: a watcher that dies inside it leaves the marker
      if [ "$low" = 0 ]; then demote "$s" & else demote & fi
      pass=$!
      low=1
    elif [ "$low" = 1 ]; then
      release &
      pass=$!
      low=0
    fi
  fi
  n=$((n + 1))
  if [ -n "$ticks" ] && [ "$n" -ge "$ticks" ]; then
    wait
    exit 0
  fi
  sleep "$period"
done
