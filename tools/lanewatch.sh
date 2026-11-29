#!/bin/sh
# sh tools/lanewatch.sh [--continue-stopped] — felix's watchdog for the lanes (X41b; the repo copy of ~/tmp/sp2/lanewatch.sh, which ran on felix
# from 2026-11-29 11:11). Demote, never stop: every SP2_LANEWATCH_PERIOD (1) s it reads the legs daemon's status (GET /api/status, host/legs/
# daemon.py: `state`, `drives`, the run's `phase`). The legs are energized when the state is enabling, on or stopped (a stopped crank still
# holds power: release is allowed from it, host/powerrules.py), or any drive is "on" (host/wiremsg.py DRIVES): lane-legs.sh's rule. While the
# legs are energized, or a run is under way, or the daemon does not answer within 1 s (unsafe: it may be stalling), every lane job tree (the processes whose command line holds /tmp/sp2-run-, and their descendants) runs under background QoS
# (`taskpolicy -b -p`, efficiency cores, throttled I/O), every tick, so a job started meanwhile is caught. Back to normal (`taskpolicy -B -p`)
# once neither holds. An unreachable daemon is unsafe, and logged once per edge (down, back). Nothing is stopped, held or signalled: only QoS.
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

# energized <json>: 0 when the legs are energized (state enabling, on or stopped, or a drive "on"); the drives are the array's own text
energized() {
  st=$(field "$1" state)
  case "$st" in enabling | on | stopped) return 0 ;; esac
  drives=$(printf '%s' "$1" | sed -n 's/.*"drives": *\[\([^]]*\)\].*/\1/p')
  case "$drives" in *'"on"'*) return 0 ;; esac
  return 1
}
# unsafe <json>: 0 when the legs must not share the CPU with a job: energized, a run under way, or no answer (an unreachable daemon is unsafe)
unsafe() {
  [ -n "$1" ] || return 0
  energized "$1" && return 0
  ph=$(field "$1" phase)
  ph=${ph:-done}
  case "$ph" in done | aborted | failed | stopped) return 1 ;; *) return 0 ;; esac
}

if [ "${1:-}" = --continue-stopped ]; then
  for p in $(tree); do kill -CONT "$p" 2>/dev/null; done
  log "continued the lane jobs stopped by the retired watcher (once, at start)"
fi
low=0
down=0
n=0
while :; do
  s=$(curl -s -m 1 "$url" 2>/dev/null)
  # the unreachable edge, logged once each way (down: no answer; up: answering again)
  if [ -z "$s" ] && [ "$down" = 0 ]; then log "daemon unreachable at $url: unsafe, lane jobs demoted (logged once per edge)"; down=1; fi
  if [ -n "$s" ] && [ "$down" = 1 ]; then log "daemon answering again"; down=0; fi
  if unsafe "$s"; then
    count=0
    for p in $(tree); do "$tp" -b -p "$p" 2>/dev/null && count=$((count + 1)); done  # every tick: a job started meanwhile is caught
    [ "$low" = 0 ] && log "unsafe (status: ${s:-no answer}): $count lane processes demoted to background QoS"
    low=1
  else
    if [ "$low" = 1 ]; then
      for p in $(tree); do "$tp" -B -p "$p" 2>/dev/null; done
      low=0
      log "safe: lane jobs back to normal QoS"
    fi
  fi
  n=$((n + 1))
  [ -z "$ticks" ] || [ "$n" -lt "$ticks" ] || exit 0
  sleep "$period"
done
