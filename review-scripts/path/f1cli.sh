#!/bin/sh
# sh review-scripts/path/f1cli.sh OUT: F1 through the real command line on the emulator's own hub: started here, on its own state and port, and stopped at the end.
out=$1
export SP2_STATE_DIR=$(mktemp -d)
U=http://127.0.0.1:8733
uv run python -m host.server 8733 --camera emu --stage-max S2 >"$out/server.log" 2>&1 &
SRV=$!
trap 'kill $SRV 2>/dev/null; wait $SRV 2>/dev/null' EXIT INT TERM
h() { echo "$ host.client $*"; uv run python -m host.client --hub $U --timeout 90 --who mode-path "$@"; r=$?; echo "[rc $r]"; return $r; }
n=0; until curl -fsS -o /dev/null $U/control.html; do n=$((n+1)); [ $n -gt 120 ] && { echo "hub never answered"; tail -20 "$out/server.log"; exit 3; }; kill -0 $SRV || { tail -20 "$out/server.log"; exit 3; }; sleep 1; done
h claim
h power enable
h sim place xy=30,0
h mode balance --test F9
h mode balance --test F1 --seed 0 --record f1cli
h status
h power release
uv run python -m bench.ballrun f1cli -o "$out/report"
echo "[ballrun rc $?]"
