export SP2_STATE_DIR=$(mktemp -d)
uv run --frozen python -m host.server 8799 127.0.0.1 --machine emu --camera emu > hub.log 2>&1 &
h() { uv run --frozen python -m host.client --hub emu:8799 --timeout 120 "$@" 2>&1 | grep -v "^\[EMU" | head -2 | cut -c1-200; }
sleep 60; h power enable; h sim place xy=-35,0
h mode balance --secs 80 > bal.log &
uv run --frozen python tmp_live.py; wait $!; cat bal.log; tail -5 hub.log | cut -c1-300
pkill -f "host.server 8799"; true
