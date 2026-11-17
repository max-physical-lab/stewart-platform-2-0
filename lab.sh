#!/bin/bash
# lab.sh: (re)start the bench console server (bench.jog) and report the bench's state.
#   ./lab.sh [on]       start (restart) the monitor on :8740 and print status; the server polls the drives/IMU until turned off
#   ./lab.sh off        fully off: fan to 0, motors braked, server stopped, serial port released ("stop" is the same)
#   ./lab.sh status     report only (exit 3 if the monitor is not running)
#   PORT=8741 ./lab.sh  another HTTP port
# One server at a time: the previous one (pidfile, strays of this repo, whatever holds the port) is stopped first, and
# the new one is started detached with its pid recorded, so nothing is left running unaccounted for.
# `cheat` on PATH: ln -sf <repo>/lab.sh ~/.local/bin/cheat
# Exit: 0 server up and board online | 2 server up but no board / board not answering | 1 server failed to start.
set -u
SELF=$0; [ -L "$SELF" ] && SELF=$(readlink "$SELF")  # `cheat` on PATH is a symlink
cd "$(dirname "$SELF")" || exit 1
ROOT=$(pwd -P)
HTTP_PORT=${PORT:-8740}
RUN="$ROOT/.lab"
PIDFILE="$RUN/jog.pid"
LOG="$RUN/jog.log"
mkdir -p "$RUN"

say() { printf '%s\n' "$*"; }

cwd_of() { lsof -a -p "$1" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p'; }

# every bench.jog process (and its uv wrapper) that belongs to this repo
jog_pids() {
  local p
  { [ -f "$PIDFILE" ] && cat "$PIDFILE"; pgrep -f 'bench\.jog' ; } 2>/dev/null | sort -u | while read -r p; do
    [ -n "$p" ] && kill -0 "$p" 2>/dev/null && [ "$(cwd_of "$p")" = "$ROOT" ] && echo "$p"
  done
}

stop_server() {
  local pids p n=0
  pids=$(jog_pids)
  if [ -z "$pids" ]; then say "server: none of ours running"; return 0; fi
  for p in $pids; do pkill -TERM -P "$p" 2>/dev/null; kill -TERM "$p" 2>/dev/null; done
  while [ $n -lt 50 ] && [ -n "$(jog_pids)" ]; do sleep 0.1; n=$((n + 1)); done
  pids=$(jog_pids)
  if [ -n "$pids" ]; then
    for p in $pids; do pkill -KILL -P "$p" 2>/dev/null; kill -KILL "$p" 2>/dev/null; done
    sleep 0.3
    say "server: old one ignored SIGTERM for 5 s, killed (pids: $(echo $pids))"
  else
    say "server: old one stopped"
  fi
  rm -f "$PIDFILE"
}

port_owner() { lsof -nP -iTCP:"$HTTP_PORT" -sTCP:LISTEN -Fp -Fc 2>/dev/null | tr '\n' ' '; }

report() {
curl -s -m 3 "http://127.0.0.1:$HTTP_PORT/api/state" | uv run python -I -c '
import json, sys
s = json.load(sys.stdin)
dev, lab = s["device"], s["lab"]
print("server: up at http://127.0.0.1:%s/ (pages: /motor /fan /imu)" % sys.argv[1])
if dev["error"]:
    print("bridge: OFFLINE - " + dev["error"])
    sys.exit(2)
print("bridge: online on %s, lab state %s" % (dev["port"], lab["state"]))
print("imu: %s" % ("answering" if s["imu"] else "NOT answering"))
m = s["motors"]
if not m:
    print("drives: none answered (is the motor supply on? CAN wiring?)")
    sys.exit(2)
for cid, st in sorted(m.items(), key=lambda kv: int(kv[0])):
    deg = st.get("deg")
    print("drive %s: %s, mode %s, %s mA, enabled=%s" % (
        cid, "%.1f deg" % deg if deg is not None else "no position reply", st.get("mode"), st.get("ma"), st.get("enabled")))
' "$HTTP_PORT"
}

post() { curl -s -m 3 -o /dev/null -H 'Content-Type: application/json' -d "$1" "http://127.0.0.1:$HTTP_PORT/api/cmd"; }

# bring the hardware to rest before the server goes away (a bridge keeps its last fan PWM and stream)
safe_off() {
  [ -n "$(jog_pids)" ] || return 0
  post '{"op":"fan","arg":0}'
  post '{"op":"stop"}'
}

case "${1:-on}" in
  on) stop_server ;;
  off|stop) safe_off; stop_server; say "cheat: OFF"; exit 0 ;;
  status) status_only=1 ;;
  *) say "usage: cheat [on|off|status]"; exit 1 ;;
esac

if [ "${status_only:-}" = 1 ]; then
  if [ -z "$(jog_pids)" ]; then say "cheat: OFF"; exit 3; fi
  report; exit $?
fi

# 1. the HTTP port must be free now; if something else holds it, say so and stop
owner=$(port_owner)
if [ -n "$owner" ]; then
  say "ERROR: TCP :$HTTP_PORT is held by another program ($owner). Not touching it; free it or use PORT=<n> ./lab.sh"
  exit 1
fi

# 2. scan for the board
ports=$(ls /dev/cu.usbmodem* 2>/dev/null)
n_ports=$(printf '%s' "$ports" | grep -c .)
if [ "$n_ports" -eq 0 ]; then
  say "board: NOT DETECTED (no /dev/cu.usbmodem*). Check the USB cable and board power; the server will connect by itself when it appears."
elif [ "$n_ports" -gt 1 ]; then
  say "board: $n_ports USB serial devices found, cannot choose: $(echo $ports). Unplug the extra one."
else
  holder=$(lsof -nP "$ports" 2>/dev/null | awk 'NR>1 {print $1"("$2")"}' | sort -u | tr '\n' ' ')
  if [ -n "$holder" ]; then
    say "board: $ports is held by $holder (close it: only one program can use the serial port)"
  else
    say "board: serial device $ports present"
  fi
fi

# 3. start the server detached, record the pid
nohup uv run python -m bench.jog --http "$HTTP_PORT" >"$LOG" 2>&1 </dev/null &
echo $! >"$PIDFILE"
say "server: starting (pid $(cat "$PIDFILE"), log $LOG)"

# 4. wait until it answers, or it dies
up=0
for _ in $(seq 1 100); do
  if curl -s -m 1 -o /dev/null "http://127.0.0.1:$HTTP_PORT/api/state"; then up=1; break; fi
  kill -0 "$(cat "$PIDFILE")" 2>/dev/null || break
  sleep 0.2
done
if [ $up -eq 0 ]; then
  say "ERROR: server did not come up. Last log lines:"
  tail -n 8 "$LOG" | sed 's/^/  | /'
  stop_server >/dev/null
  exit 1
fi
sleep 1.5  # first scan of the drives

report
