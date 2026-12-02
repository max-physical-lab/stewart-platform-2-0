#!/bin/sh
# sh tools/rtf.sh [--quiet-min N] <command …>: an RTF / timing measurement on this machine.
#
# Why: SP2_LOCAL=1 sh tools/lane.sh runs a job niced (10), and on Apple Silicon a niced process
# lands on the efficiency cores: the same kernel measured 110 µs/step there against 56 on a P core,
# and sessions running side by side made the numbers incomparable. This script makes the number
# clean:
#  1. exclusive: one RTF job machine-wide, lockf -k /tmp/sp2-rtf.lock (SP2_RTF_LOCK); a waiter
#     queues on the lock and says who holds it (the holder's note, <lock>.info);
#  2. not niced, and `taskpolicy -t 0 -l 0` (the highest throughput and latency tiers). macOS has
#     no "pin to P cores" call: priority/QoS is the only request, and the scheduler places an
#     unthrottled, non-background process on P cores first. Plain command if taskpolicy refuses;
#  3. waits until the machine is quiet: 1-min load < the P-core count (hw.perflevel0.physicalcpu)
#     for up to --quiet-min minutes (default 5), then runs anyway with a warning;
#  4. records the conditions on stderr and in the job's environment: SP2_RTF_LOAD_BEFORE,
#     SP2_RTF_TWIN (paused|busy|down: the live twin on dev's port idles at ~0 CPU with no page
#     connected), SP2_RTF_OTHERS (pids of other sim processes); a closing line has the load after;
#  5. runs where it was started (SP2_LOCAL=1), one worker (SP2_WORKERS=1).
#
#   sh tools/rtf.sh uv run python -m space.bench
#   sh tools/rtf.sh --quiet-min 1 uv run python -m evals.record sway
# Test hooks: SP2_RTF_LOCK, SP2_RTF_LOAD (a fixed 1-min load), SP2_RTF_PCORES, SP2_RTF_POLL (s),
# SP2_RTF_NO_TASKPOLICY.
set -u
. "$(dirname "$0")/plat.sh"
lockf_cmd=$(plat_lockf_cmd "$(dirname "$0")")  # the lockf command word (the lock below)
lock=${SP2_RTF_LOCK:-/tmp/sp2-rtf.lock}
usage() { echo "usage: sh tools/rtf.sh [--quiet-min N] <command …>  (a && b: sh -c 'a && b')" >&2; exit 2; }

load1() {
  [ -z "${SP2_RTF_LOAD:-}" ] || { echo "$SP2_RTF_LOAD"; return; }
  plat_loadavg
}
pcores() {
  [ -z "${SP2_RTF_PCORES:-}" ] || { echo "$SP2_RTF_PCORES"; return; }
  plat_pcores_physical
}
devport=$(jq -r .services.dev.port "$(dirname "$0")/../deploy/endpoints.json") || { echo "rtf: needs jq and deploy/endpoints.json" >&2; exit 2; }
twin() {  # paused | busy | down
  pid=$(lsof -ti tcp:"$devport" -sTCP:LISTEN 2>/dev/null | head -1)
  [ -n "$pid" ] || { echo down; return; }
  cpu=$(ps -o %cpu= -p "$pid" | tr -d ' ')
  awk -v c="${cpu:-0}" 'BEGIN { print (c < 3) ? "paused" : "busy" }'
}
others() {  # pids of other sim processes (not this script)
  ps -axo pid=,command= | grep -E 'host\.(server|perf|record|battery)|mech\.sim|balance\.|space\.|pytest|tools/lane\.sh' \
    | grep -v -e grep -e 'tools/rtf.sh' | awk '{printf "%s%s", sep, $1; sep=","}'
}

if [ "${1:-}" != --inner ]; then
  quiet=5
  if [ "${1:-}" = --quiet-min ]; then [ $# -ge 3 ] || usage; quiet=$2; shift 2; fi
  case $quiet in '' | *[!0-9.]*) usage ;; esac
  [ $# -gt 0 ] || usage
  said=
  while :; do
    SP2_RTF_QUIET=$quiet $lockf_cmd -k -s -t 0 "$lock" sh "$0" --inner "$@"
    r=$?
    [ $r -eq 75 ] || exit $r  # the job's own 75 is mapped to 1 inside
    if [ -z "$said" ]; then
      echo "rtf: waiting for the RTF lock, held by: $(cat "$lock.info" 2>/dev/null || echo unknown)" >&2
      said=1
    fi
    sleep "${SP2_RTF_POLL:-2}"
  done
fi

shift  # --inner
quiet=${SP2_RTF_QUIET:-5}
echo "user=$(id -un) cwd=$PWD since=$(date +%H:%M:%S) cmd=$*" >"$lock.info"
trap 'rm -f "$lock.info"' EXIT
trap 'exit 143' INT TERM
pc=$(pcores)
end=$(($(date +%s) + $(awk -v m="$quiet" 'BEGIN { printf "%d", m * 60 }')))
while :; do
  l=$(load1)
  awk -v l="$l" -v p="$pc" 'BEGIN { exit !(l < p) }' && break
  if [ "$(date +%s)" -ge "$end" ]; then
    echo "rtf: WARNING machine not quiet after $quiet min (1-min load $l >= $pc P cores): measuring anyway" >&2
    break
  fi
  sleep "${SP2_RTF_POLL:-2}"
done
SP2_RTF_LOAD_BEFORE=$l
SP2_RTF_TWIN=$(twin)
SP2_RTF_OTHERS=$(others)
export SP2_RTF_LOAD_BEFORE SP2_RTF_TWIN SP2_RTF_OTHERS SP2_LOCAL=1 SP2_WORKERS=1
echo "rtf: load before $l (P cores $pc), twin :$devport $SP2_RTF_TWIN, other sim pids: ${SP2_RTF_OTHERS:-none}" >&2
if [ -z "${SP2_RTF_NO_TASKPOLICY:-}" ] && taskpolicy -t 0 -l 0 true 2>/dev/null; then
  set -- taskpolicy -t 0 -l 0 "$@"
fi
"$@"
r=$?
[ $r -ne 75 ] || r=1
echo "rtf: after load $(load1), exit $r" >&2
exit $r
