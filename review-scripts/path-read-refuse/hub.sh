export SP2_STATE_DIR=$(mktemp -d); U=http://127.0.0.1:8733; out=$1
uv run python $out/hub_refuse.py 8733 --camera emu --stage-max S2 >$out/server.log 2>&1 & SRV=$!
trap 'kill $SRV 2>/dev/null; wait $SRV 2>/dev/null' EXIT
h() { echo "$ $*"; uv run python -m host.client --hub $U --timeout 40 --who path-read "$@" 2>&1 | grep -v UV_ | cut -c1-700; }
n=0; until curl -fsS -o /dev/null $U/control.html 2>/dev/null; do n=$((n+1)); [ $n -gt 90 ] && { tail -20 $out/server.log; exit 3; }; kill -0 $SRV || { tail -20 $out/server.log; exit 3; }; sleep 1; done
echo "up after $n s"; h claim; h power motor on
for i in 1 2 3 4 5 6 7 8; do r=$(h power enable); echo "$r" | tail -1; echo "$r" | grep -qi "refus\|error\|not " || break; sleep 2; done
h status | head -c 900
for t in F17 F16 F15; do h mode balance --test $t --seed 0; done
h status | head -c 900; h power release
