#!/bin/sh
# deploy/sp2-host.sh <sim|real|camd>: what every com.stewart2.<svc> plist runs (deploy/launchd/*.plist.in), from the service's
# deploy directory (~/deploy/<svc> -> ~/deploy/sp2-<sha12>). One place for what a service needs before Python starts:
#   1. its environment: ~/sp2-state/env/<svc>.env (SP2_MACHINE, SP2_CAMERA, SP2_RIG, SP2_SHADOW; the only environment file), then
#      SP2_STATE_DIR, SP2_SERVICE and SP2_ALLOW (deploy/endpoints.json `allow`). The SIM hub's state is ~/sp2-state/sim: its machine
#      is another machine (the emulator's magnets, landing and turns), so its calibration, last pose, vision log, tapes and runs are
#      its own (12-01: they were the real machine's, and a trim or Follow on SIM wrote the real machine's calibration.json);
#   2. its address: a tailnet service waits for its Tailscale IP (every 2 s, at most SP2_WAIT_S=180 s). At boot launchd starts it
#      before Tailscale has the address; the old plist's server died on bind every 10 s and wrote a 52 MB traceback log. Not
#      up in time -> exit 75 (EX_TEMPFAIL): launchd retries after ThrottleInterval (KeepAlive SuccessfulExit=false);
#   3. its logs: ~/sp2-state/logs/<svc>.{out,err}.log over 50 MB are copied to .1 (.1 -> .2 -> .3) and truncated (launchd holds
#      them open, O_APPEND: a rename would leave it writing into .1);
#   4. exec (the plist's SIGTERM reaches Python: the hub stops the drives and closes): host.server <port> <ip> --machine M
#      [--camera C: SP2_CAMERA, e.g. emu for the SIM hub's emulator] (the rig: SP2_RIG in the environment, which host/machsel.py
#      rig_kind reads; host.server has no --rig) [--log <links>/link-<utc>.jsonl: the real machine's only, the bench's record; an
#      emulator's run is reproduced, not kept: an always-on SIM hub's raw wire at 800 Hz would only fill the disk];
#      camd: vision.camd --bind <ip> --port <port>.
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
set -a
. "$envfile"
set +a
hub=$state
[ "$svc" != sim ] || hub="$state/sim"
mkdir -p "$hub"
SP2_STATE_DIR=$hub SP2_SERVICE=$svc
ep="$root/deploy/endpoints.json"
SP2_ALLOW=$(jq -r '.allow | [.[]] | join(",")' "$ep") || { echo "sp2-host: needs jq and $ep" >&2; exit 78; }
export SP2_STATE_DIR SP2_SERVICE SP2_ALLOW
port=$(jq -r ".services.$svc.port" "$ep") bind=$(jq -r ".services.$svc.bind" "$ep") host=$(jq -r ".services.$svc.host" "$ep")
if [ "$bind" = tailnet ]; then ip=$(jq -r ".hosts.$host.ip" "$ep"); else ip=127.0.0.1; fi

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
  exec uv run --frozen python -m vision.camd --bind "$ip" --port "$port"
fi
set -- "$port" "$ip" --machine "$machine"
[ -z "${SP2_CAMERA:-}" ] || set -- "$@" --camera "$SP2_CAMERA"
case $machine in
real*)
  mkdir -p "$state/links"
  set -- "$@" --log "$state/links/link-$(date -u +%Y%m%d-%H%M%S).jsonl"
  ;;
esac
exec uv run --frozen python -m host.server "$@"
