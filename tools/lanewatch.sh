#!/bin/sh
# sh tools/lanewatch.sh [--continue-stopped] — felix's watchdog for the lanes (X41b; the repo copy of ~/tmp/sp2/lanewatch.sh, which ran on felix
# from 2026-11-29 11:11). Demote, never stop: every SP2_LANEWATCH_PERIOD (1) s it reads the legs daemon's status (GET /api/status, host/legs/
# daemon.py: `state` and the run's `phase`). While the legs are unsafe (state not off/stopped/fault, or the run not finished, or no status
# within 1 s), every lane job tree (the processes whose command line holds /tmp/sp2-run-, and their descendants) runs under background QoS
# (`taskpolicy -b -p`, efficiency cores, throttled I/O), every tick, so a job started meanwhile is caught. Back to normal (`taskpolicy -B -p`)
# once safe. A daemon that does not answer counts as unsafe (it is not a guess that the legs are off). Nothing is stopped or signalled.
#
#   --continue-stopped   once, at start: SIGCONT to the lane jobs (the retired SIGSTOP watcher may have left some stopped). Felix only: on oscar
#                        it would continue real jobs of this Mac, so it is never the default.
# Environment (tests and overrides): SP2_LEGS_STATUS_URL (default: service legsd in deploy/endpoints.json), SP2_LANEWATCH_PERIOD (1 s),
# SP2_LANEWATCH_TICKS (run this many ticks, then exit; default: forever), SP2_LANEWATCH_TASKPOLICY (default /usr/sbin/taskpolicy),
# SP2_LANEWATCH_DIR (default ~/tmp/sp2: the pid file and the log lanewatch.log).
# The status is read with the shell alone (grep/sed on the JSON's two fields): no python, no jq, in the watchdog's own path.
#   sh tools/lanewatch.sh            (the persistent run: see deploy/launchd/com.stewart2.lanewatch.plist)

set -u
dir=${SP2_LANEWATCH_DIR:-$HOME/tmp/sp2}
# The legs status URL: service legsd in deploy/endpoints.json (the one host table; one entry per line), read once with sed.
ep="$(dirname "$0")/../deploy/endpoints.json"
lhost=$(sed -n 's/.*"legsd": *{"host": *"\([a-z]*\)".*/\1/p' "$ep" 2>/dev/null)
lport=$(sed -n 's/.*"legsd": *{.*"port": *\([0-9]*\).*/\1/p' "$ep" 2>/dev/null)
lip=$(sed -n "s/.*\"${lhost:-none}\": *{\"ip\": *\"\([0-9.]*\)\".*/\1/p" "$ep" 2>/dev/null)
url=${SP2_LEGS_STATUS_URL:-http://$lip:$lport/api/status}
case "$url" in http://:* | http://*:/*) echo "lanewatch: no legsd host or port in $ep" >&2; exit 2 ;; esac
period=${SP2_LANEWATCH_PERIOD:-1}
ticks=${SP2_LANEWATCH_TICKS:-}
tp=${SP2_LANEWATCH_TASKPOLICY:-/usr/sbin/taskpolicy}
mkdir -p "$dir"
echo $$ >"$dir/lanewatch.pid"
log() { echo "$(date '+%F %T') $*" | cut -c1-400 >>"$dir/lanewatch.log"; }

kids() { for c in $(pgrep -P "$1" 2>/dev/null); do echo "$c"; kids "$c"; done; }
tree() { for p in $(pgrep -f /tmp/sp2-run- 2>/dev/null); do echo "$p"; kids "$p"; done | sort -u; }

# field <json> <key>: the first "<key>": "<value>" in the text (the status is flat strings; `state` precedes the run object)
field() { printf '%s' "$1" | tr ',{}' '\n\n\n' | sed -n "s/.*\"$2\": *\"\\([a-z_]*\\)\".*/\\1/p" | head -1; }

# safe <json>: 1 when the legs are not driving (state off, stopped or fault) and the run is over (phase done, aborted, failed or stopped)
safe() {
  [ -n "$1" ] || { echo 0; return; }
  st=$(field "$1" state); ph=$(field "$1" phase); ph=${ph:-done}
  case "$st" in off | stopped | fault) ;; *) echo 0; return ;; esac
  case "$ph" in done | aborted | failed | stopped) echo 1 ;; *) echo 0 ;; esac
}

if [ "${1:-}" = --continue-stopped ]; then
  for p in $(tree); do kill -CONT "$p" 2>/dev/null; done
  log "continued the lane jobs stopped by the retired watcher (once, at start)"
fi
low=0
n=0
while :; do
  s=$(curl -s -m 1 "$url" 2>/dev/null)
  if [ "$(safe "$s")" = 1 ]; then
    if [ "$low" = 1 ]; then
      for p in $(tree); do "$tp" -B -p "$p" 2>/dev/null; done
      low=0
      log "safe: lane jobs back to normal QoS"
    fi
  else
    count=0
    for p in $(tree); do "$tp" -b -p "$p" 2>/dev/null && count=$((count + 1)); done  # every tick: a job started meanwhile is caught
    [ "$low" = 0 ] && log "unsafe (status: ${s:-unreadable}): $count lane processes demoted to background QoS"
    low=1
  fi
  n=$((n + 1))
  [ -z "$ticks" ] || [ "$n" -lt "$ticks" ] || exit 0
  sleep "$period"
done
