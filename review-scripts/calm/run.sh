#!/bin/sh
# run.sh SET [args]: builds the bridge (and the one on the pose filter of before, rtold), runs the set on four cores into $OUT
set -eu
D=$(cd "$(dirname "$0")" && pwd); R=$(cd "$D/../.." && pwd); set_=$1; shift
cargo build -q --release --manifest-path "$D/rtbridge/Cargo.toml"
if [ ! -x "$D/rtold/target/release/rtbridge" ]; then
  git -C "$R" fetch -q origin 0cd86b735ef389224aa57cbe1b824d9d27819aef
  rm -rf "$R/../old"; git -C "$R" worktree add -q --detach "$R/../old" 0cd86b735ef389224aa57cbe1b824d9d27819aef
  mkdir -p "$R/../old/review-scripts/calm"; cp -R "$D/rtbridge" "$R/../old/review-scripts/calm/"
  cargo build -q --release --manifest-path "$R/../old/review-scripts/calm/rtbridge/Cargo.toml" --target-dir "$D/rtold/target"
fi
cd "$R"
uv run python "$D/jobs.py" "$set_" "$@" > "$OUT/$set_.json"
PYTHONPATH=. uv run python "$D/calmsim.py" "$OUT/$set_.json" -j 4 -o "$OUT/$set_.jsonl"
