#!/bin/sh
# loss.sh N MAIN [HOLDS]: the host of MAIN and this branch's, with the daemon's streams cut or held up; HOLDS seeds of the ball held with nothing lost
set -eu
D=$(cd "$(dirname "$0")" && pwd); R=$(cd "$D/../.." && pwd); n=$1; base=$2
cargo build -q --release --manifest-path "$D/rtbridge/Cargo.toml"
[ -d "$R/../before" ] || git -C "$R" worktree add -q --detach "$R/../before" "$base"
mkdir -p "$R/../before/web/assets"; cp -R "$R/web/assets/." "$R/../before/web/assets/"
export PYTHONPATH=.:"$D"
if [ -n "${3:-}" ]; then
  cd "$R/../before"; uv run --project "$R" python "$D/why.py" "$3" "$OUT/why.jsonl" main
  cd "$R"; uv run python "$D/why.py" "$3" "$OUT/why.jsonl" new pose10=10,0 input10=0,10 both10=10,10 > "$OUT/why.txt"; cat "$OUT/why.txt"
fi
cd "$R/../before"; uv run --project "$R" python "$D/lossim.py" "$n" "$OUT/main.jsonl" main
cd "$R"; uv run python "$D/lossim.py" "$n" "$OUT/new.jsonl" new
uv run python "$D/losstab.py" "$OUT/main.jsonl" "$OUT/new.jsonl" > "$OUT/table.txt"; cat "$OUT/table.txt"
