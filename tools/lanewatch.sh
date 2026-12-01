#!/bin/sh
# Not tools/lane-mem.sh: that is the memory watchdog, which SIGSTOPs jobs.
# sh tools/lanewatch.sh [--continue-stopped] — felix's watchdog for the lanes (X41b; the repo copy of ~/tmp/sp2/lanewatch.sh, which ran on felix
# from 2026-11-29 11:11). Demote, never stop: every SP2_LANEWATCH_PERIOD (1) s it reads the real hub's status (GET /api/deploy:
# `state`, `drives`; source below). The legs are energized when the state is enabling, on or stopped (a stopped crank still
# holds power: release is allowed from it, host/safety/powerrules.py), or any drive is "on" (host/link/wiremsg.py DRIVES): lane-legs.sh's rule. While the
# legs are energized, or a run is under way, or the daemon does not answer within 1 s (unsafe: it may be stalling), every lane job tree (the processes whose command line holds /tmp/sp2-run-, and their descendants) runs under background QoS
# (`taskpolicy -b -p`, efficiency cores, throttled I/O), every tick, so a job started meanwhile is caught. Back to normal (`taskpolicy -B -p`)
# once neither holds. An unreachable daemon is unsafe, and logged once per edge (down, back). Nothing is stopped or held; only QoS changes (except the one-time SIGCONT of --continue-stopped).
#
#   --restore            once, and exit: every lane job tree back to normal QoS (taskpolicy -B -p), and the demotion marker removed.
#                        install.sh --uninstall runs it after the watchdog has stopped, so no job is left throttled with nothing watching.
#   --continue-stopped   once, at start: SIGCONT to the lane jobs (the retired SIGSTOP watcher may have left some stopped). Felix only: on oscar
#                        it would continue real jobs of this Mac, so it is never the default.
# Environment (tests and overrides): SP2_LEGS_STATUS_URL, SP2_ENDPOINTS (the table; default deploy/endpoints.json),
# SP2_LANEWATCH_PERIOD (1 s), SP2_LANEWATCH_MATCH (the lane jobs' command-line marks, |-separated, default /tmp/sp2-run-|<lane dir>/:
# run.sh's jobs and every job lane.sh admits, whose lockf on the lane dir's slot locks is in its command line: the CI runner's too, 12-01),
# SP2_LANEWATCH_TICKS (run this many ticks, then exit; default: forever), SP2_LANEWATCH_TASKPOLICY (default /usr/sbin/taskpolicy),
# SP2_LANEWATCH_DIR (default ~/tmp/sp2: the pid file and the log lanewatch.log).
# The status is read with the shell alone (grep/sed on the JSON's two fields): no python, no jq, in the watchdog's own path.
#   sh tools/lanewatch.sh            (the persistent run: see deploy/launchd/com.stewart2.lanewatch.plist)
#   sh tools/lanewatch.sh --print-url   (the status URL it would read, and nothing else)
#
# The source of the status: the real hub (GET /api/deploy: its `power` block, state and drives; the hub has no run phase over HTTP, so a
# run shows only through the drives; a top-level state, the retired legs daemon's shape, reads alike). An answer with no state is
# unknown, so unsafe. Override: SP2_LEGS_STATUS_URL (any URL answering either shape).
# A demotion leaves $dir/lanewatch.demoted: a watchdog that starts with one (the previous instance, or a retired ad hoc one) releases the
# jobs at its first safe tick.

set -u
dir=${SP2_LANEWATCH_DIR:-$HOME/tmp/sp2}
# The status URL: service real in deploy/endpoints.json (the one host table; one entry per line), read once with sed.
ep=${SP2_ENDPOINTS:-$(dirname "$0")/../deploy/endpoints.json}
# service_url <name> <path>: http://<the service's address>:<its port><path>, both from the one host table (empty when it has none)
service_url() {
  h=$(sed -n "s/.*\"$1\": *{[^}]*\"host\": *\"\([a-z]*\)\".*/\1/p" "$ep" 2>/dev/null)
  p=$(sed -n "s/.*\"$1\": *{[^}]*\"port\": *\([0-9]*\).*/\1/p" "$ep" 2>/dev/null)
  ip=$(sed -n "s/.*\"${h:-none}\": *{\"ip\": *\"\([0-9.]*\)\".*/\1/p" "$ep" 2>/dev/null)
  [ -n "$ip" ] && [ -n "$p" ] && echo "http://$ip:$p$2"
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
match=${SP2_LANEWATCH_MATCH:-/tmp/sp2-run-|${SP2_LANE_DIR:-/tmp/sp2-lane-gb}/}
tree() {
  ps -Ao pid=,ppid=,command= 2>/dev/null | M="$match" awk '
    BEGIN { n = split(ENVIRON["M"], mark, "|") }
    { pid[NR] = $1; ppid[NR] = $2; for (k = 1; k <= n; k++) if (mark[k] != "" && index($0, mark[k])) job[$1] = 1 }
    END {
      do { grew = 0; for (i = 1; i <= NR; i++) if (!(pid[i] in job) && (ppid[i] in job)) { job[pid[i]] = 1; grew = 1 } } while (grew)
      for (p in job) print p
    }' | sort -u
}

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
# unsafe <json>: 0 when the legs must not share the CPU with a job: energized, a run under way, no answer (an unreachable daemon is unsafe),
# or an answer with no state (the real hub before its session is built: its power is unknown)
unsafe() {
  [ -n "$1" ] || return 0
  [ -n "$(field "$1" state)" ] || return 0
  energized "$1" && return 0
  ph=$(field "$1" phase)
  ph=${ph:-done}
  case "$ph" in done | aborted | failed | stopped) return 1 ;; *) return 0 ;; esac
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
down=0
n=0
log "status: real hub at $url"
while :; do
  s=$(curl -s -m 1 "$url" 2>/dev/null)
  # the unreachable edge, logged once each way (down: no answer; up: answering again)
  if [ -z "$s" ] && [ "$down" = 0 ]; then log "daemon unreachable at $url: unsafe, lane jobs demoted (logged once per edge)"; down=1; fi
  if [ -n "$s" ] && [ "$down" = 1 ]; then log "daemon answering again"; down=0; fi
  if unsafe "$s"; then
    count=0
    for p in $(tree); do "$tp" -b -p "$p" 2>/dev/null && count=$((count + 1)); done  # every tick: a job started meanwhile is caught
    [ "$low" = 0 ] && log "unsafe: $count lane processes demoted to background QoS (status: ${s:-no answer})"  # count first: the 400-char cut eats a long status
    low=1
    : >"$dir/lanewatch.demoted"
  else
    if [ "$low" = 1 ]; then
      for p in $(tree); do "$tp" -B -p "$p" 2>/dev/null; done
      low=0
      rm -f "$dir/lanewatch.demoted"
      log "safe: lane jobs back to normal QoS"
    fi
  fi
  n=$((n + 1))
  [ -z "$ticks" ] || [ "$n" -lt "$ticks" ] || exit 0
  sleep "$period"
done
