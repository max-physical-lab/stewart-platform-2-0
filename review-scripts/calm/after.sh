#!/bin/sh
# after.sh [n] [filters]: table.sh's rows of the host after #1936, by themselves
set -eu
D=$(cd "$(dirname "$0")" && pwd); R=$(cd "$D/../.." && pwd); n=${1:-20}; F=${2:-30/500,60/150,120/30}; cd "$R"
cargo build -q --release --manifest-path "$D/rtbridge/Cargo.toml"
uv run python "$D/jobs.py" table after "$F" rtbridge "$n" > "$OUT/after.json"
PYTHONPATH=. uv run python "$D/calmsim.py" "$OUT/after.json" -j 4 -o "$OUT/after.jsonl"
uv run python "$D/tab.py" "$OUT/after.jsonl" kind,host,eng,f > "$OUT/table.txt"
cat "$OUT/table.txt"
