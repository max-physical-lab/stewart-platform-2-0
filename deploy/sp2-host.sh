#!/bin/sh
# deploy/sp2-host.sh <sim|real|camd>: what every com.stewart2.<svc> plist runs (deploy/launchd/*.plist.in), from the service's
# deploy directory (~/deploy/<svc> -> ~/deploy/sp2-<sha12>). One place for what a service needs before Python starts:
#   1. its environment: ~/sp2-state/env/<svc>.env (SP2_MACHINE, SP2_CAMERA, SP2_STAGE_MAX, SP2_RIG; the only environment file), then
#      SP2_STATE_DIR, SP2_SERVICE and SP2_ALLOW (deploy/endpoints.json `allow`). The SIM hub's state is ~/sp2-state/sim: its machine
#      is another machine (the emulator's magnets, landing and turns), so its calibration, last pose, vision log, tapes and runs are
#      its own (12-01: they were the real machine's, and a trim or Follow on SIM wrote the real machine's calibration JSON);
#   2. its address: a tailnet service waits for its Tailscale IP (every 2 s, at most SP2_WAIT_S=180 s). At boot launchd starts it
#      before Tailscale has the address; the old plist's server died on bind every 10 s and wrote a 52 MB traceback log. Not
#      up in time -> exit 75 (EX_TEMPFAIL): launchd retries after ThrottleInterval (KeepAlive SuccessfulExit=false);
#   3. its logs: ~/sp2-state/logs/<svc>.{out,err}.log over 50 MB are copied to .1 (.1 -> .2 -> .3) and truncated (launchd holds
#      them open, O_APPEND: a rename would leave it writing into .1);
#   4. run as a child (not exec: the crash reporter runs after it; <state>/crashes/<svc>.run tells it this instance's start, where its
#      lines begin in the error log and its pids). launchd's TERM/INT/HUP are passed on to it (the hub stops the drives
#      and closes), and a stop this way is no crash; a child still running SP2_STOP_GRACE_S (30 s) later is killed (KILL), as is one that
#      stops answering its probe (the liveness probe below: status 70, a crash). host.server <port> <ip> --machine M [--camera C: SP2_CAMERA, e.g. emu for the SIM
#      hub's emulator] [--stage-max S: SP2_STAGE_MAX, the furthest ladder stage the hub opens (S1, S2); unset, no stage mode runs] (the rig: SP2_RIG in the environment, which host/session/machsel.py rig_kind reads; host.server has no --rig)
#      [--log <links>/link-<utc>.jsonl: the real machine's only, the bench's record; an emulator's run is reproduced, not kept: an
#      always-on SIM hub's raw wire at 800 Hz would only fill the disk]; camd: vision.camd --bind <ip> --port <port>.
#      Exit status (docs/entrypoints.md): 128+N with N a stop signal (1, 2, 15) = a stop, logged by deploy/crashreport.sh, never filed;
#      any other non-zero status without a stop from launchd is a crash (a crash signal such as 134 or 139 included): crashreport.sh
#      counts it and reports it to GitHub (crash / severity:high); 137 (KILLed after the stop grace) and 70 (stopped by the liveness
#      probe) are crashes too (#375). The status itself is passed on unchanged: launchd's KeepAlive
#      {SuccessfulExit = false} restarts it.
set -u
svc=${1:-}
here=$(cd "$(dirname "$0")" && pwd)
. "$here/endpoints.sh"
# jq is required here (first use: sp2_services reads the table through it); launchd's PATH (deploy/launchd/*.plist.in) includes /opt/homebrew/bin, where Homebrew's jq is.
services=$(sp2_services "$here/endpoints.json") || { echo "sp2-host: needs jq and $here/endpoints.json" >&2; exit 78; }
sp2_has "$services" "$svc" || { echo "usage: sh deploy/sp2-host.sh $services" >&2; exit 64; }
root=$(dirname "$here")
cd "$root" || exit 78
. "$root/tools/plat.sh"
state=${SP2_STATE_DIR:-$HOME/sp2-state}
envfile="$state/env/$svc.env"
[ -r "$envfile" ] || { echo "sp2-host: no $envfile (SP2_MACHINE=…): docs/entrypoints.md" >&2; exit 78; }
ep="$root/deploy/endpoints.json"
. "$here/svc-env.sh"  # the environment, read the way deploy-felix.sh's --check reads it
sp2_service_env "$svc" "$state" "$ep" || { echo "sp2-host: needs jq and $ep, and a readable $envfile" >&2; exit 78; }
mkdir -p "$SP2_STATE_DIR"
port=$(jq -r ".services.$svc.port" "$ep") bind=$(jq -r ".services.$svc.bind" "$ep") host=$(jq -r ".services.$svc.host" "$ep")
if [ "$bind" = tailnet ]; then ip=$(jq -r ".hosts.$host.ip" "$ep"); else ip=127.0.0.1; fi

grace=${SP2_STOP_GRACE_S:-30} every=${SP2_PROBE_S:-10} most=${SP2_PROBE_FAILS:-6}
for k in grace every most; do  # (checked before the tailnet wait: a bad knob is told at once; whole seconds/counts of at least 1: a 0 or a word would break the arithmetic below)
  eval "v=\$$k"; case $v in ''|*[!0-9]*|0) echo "sp2-host: $k=$v is not a whole number >= 1" >&2; exit 78;; esac
done

waited=0 limit=${SP2_WAIT_S:-180}
until ifconfig 2>/dev/null | grep -q "inet $ip "; do
  if [ "$waited" -ge "$limit" ]; then
    echo "sp2-host: $ip is not up after ${limit} s (Tailscale?); exit 75, launchd tries again" >&2
    exit 75
  fi
  sleep 2
  waited=$((waited + 2))
done

logs="$state/logs"
mkdir -p "$logs"
for f in "$logs/$svc.out.log" "$logs/$svc.err.log"; do
  if [ "$(plat_size "$f")" -gt $((${SP2_LOG_MAX_MB:-50} * 1048576)) ]; then
    [ ! -e "$f.2" ] || mv -f "$f.2" "$f.3"
    [ ! -e "$f.1" ] || mv -f "$f.1" "$f.2"
    cp -p "$f" "$f.1" && : > "$f"
  fi
done

machine=${SP2_MACHINE:-emu}
if [ "$svc" = camd ]; then
  set -- --bind "$ip" --port "$port"
  module=vision.camd
else
  set -- "$port" "$ip" --machine "$machine"
  [ -z "${SP2_CAMERA:-}" ] || set -- "$@" --camera "$SP2_CAMERA"
  [ -z "${SP2_STAGE_MAX:-}" ] || set -- "$@" --stage-max "$SP2_STAGE_MAX"
  case $machine in
  real*)
    mkdir -p "$state/links"
    set -- "$@" --log "$state/links/link-$(date -u +%Y%m%d-%H%M%S).jsonl"
    ;;
  esac
  module=host.server
fi
probe=$(sp2_probe "$ep" "$svc")
child= py= stopping= wedged= answered= fails=0
end_child() {  # TERM to the child; still running after $grace s (inside the plist's ExitTimeOut 60): KILL to it and its own child (uv's python)
  kill -TERM "$child" 2>/dev/null
  ( sleep "$grace"; kill -0 "$child" 2>/dev/null || exit 0; echo "wrapper_kill=$grace" >> "$run"; pkill -KILL -P "$child"; kill -KILL "$child" 2>/dev/null ) &
}
trap 'stopping=1; [ -z "$child" ] || end_child' TERM INT HUP
# this instance's record for deploy/crashreport.sh: where its lines start in the error log (the log holds earlier instances too: #388, #397
# and #371 quoted an older instance's fatal line), its processes (a jetsam report names the pids it killed), and a KILL from end_child
run="$state/crashes/$svc.run"
mkdir -p "$state/crashes"
printf 'start=%s\nfrom=%s\n' "$(date +%s)" "$(plat_size "$logs/$svc.err.log")" > "$run"
uv run --frozen python -m "$module" "$@" &
child=$!
echo "pid=$child" >> "$run"
# the liveness probe: once the service has answered its probe (deploy/endpoints.json, as deploy-felix.sh polls it), `most` misses in a row
# (every $every s) stop it the same way, and the wrapper's status is 70 (EX_SOFTWARE): a crash, filed (12-05: the REAL hub stopped answering
# at 100% CPU for 9 min unseen; TERM did not stop it, launchd killed only this wrapper and the next hub died on bind: #375)
tick=0
while kill -0 "$child" 2>/dev/null; do
  sleep 1 & wait $!  # (1 s ticks: an exit is seen within one; wait: a trapped stop interrupts it)
  tick=$((tick + 1))
  if [ -z "$py" ]; then  # uv's python, once it runs
    py=$(pgrep -P "$child" 2>/dev/null | head -n 1)
    [ -z "$py" ] || echo "pid=$py" >> "$run"
  fi
  [ -z "$stopping$wedged" ] && [ $((tick % every)) -eq 0 ] && kill -0 "$child" 2>/dev/null || continue
  if curl -sf -m 5 -o /dev/null "http://$ip:$port$probe"; then
    answered=1 fails=0
  elif [ -n "$answered" ] && fails=$((fails + 1)) && [ "$fails" -ge "$most" ]; then
    echo "sp2-host: $svc has not answered $probe for $((fails * every)) s: stopping it (TERM, KILL after ${grace} s)" >&2
    wedged=1
    end_child
  fi
done
wait "$child"; rc=$?
[ -z "$wedged" ] || rc=70
# a stop by signal (128+N, the reporter decides) is logged and never filed; any other non-zero status is a crash unless launchd asked for the stop
if [ "$rc" -ne 0 ] && { [ -z "$stopping" ] || [ "$rc" -gt 128 ]; }; then
  sh "$here/crashreport.sh" "$svc" "$rc" "$state" "$root" || true
fi
exit "$rc"
