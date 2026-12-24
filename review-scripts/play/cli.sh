#!/bin/sh
# cli.sh OUT PORT "TEST SEED"...: each on the emulated hub through the real command line; between them the word, the plate and the ball
out=$1; port=$2; shift 2; mkdir -p "$out"
export SP2_STATE_DIR=$out/state SP2_NO_JOBDESK=x; mkdir -p $SP2_STATE_DIR
U=http://127.0.0.1:$port
uv run python -m host.server $port --camera emu --stage-max S2 >"$out/server.log" 2>&1 &
SRV=$!
trap 'kill $SRV 2>/dev/null; wait $SRV 2>/dev/null' EXIT INT TERM
h() { echo "$ host.client $*"; uv run python -m host.client --hub $U --timeout 90 --who path-play "$@" 2>/dev/null; r=$?; echo "[rc $r]"; return $r; }
n=0; until curl -fsS -o /dev/null $U/control.html; do n=$((n+1)); [ $n -gt 120 ] && { echo "hub never answered"; exit 3; }; kill -0 $SRV || { tail -20 "$out/server.log"; exit 3; }; sleep 1; done
h claim; h power motor on
n=0; until h power enable; do n=$((n+1)); [ $n -gt 40 ] && break; sleep 2; done
for t in "$@"; do set -- $t
  h sim place xy=30,0; echo "== $1 $2 $(date +%T)"
  h mode balance --test $1 --seed $2 --record cli-$1-$2
  h status; uv run python -m host.client --hub $U frame 2>/dev/null > "$out/frame-$1-$2.json"
done
h power release
uv run python -m bench.ballrun 'cli-*' -o "$out/report" 2>&1 | tail -40
