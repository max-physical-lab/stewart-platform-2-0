#!/bin/sh
# Builds of the engine with one number changed, in throwaway copies under $1: never in the checkout. Prints each one's lag (enginelag.py) and binary.
#   steady   the pose filter's stop planned for a steady tick (no 0.62..25 ms window: crank budget 2254 -> 3600 deg/s2)
#   steadyA  that, and the budget 4900 deg/s2 (the law's own share of the guard, host/safety/accel.py A_PLAN) with 1800 deg/s2 an axis
set -eu
here=$(cd "$(dirname "$0")/.." && pwd); out=$1
for n in steady steadyA; do
  d=$out/$n; mkdir -p "$d/review-scripts" "$d/rtcore" "$d/firmware/g474"
  cp -r "$here/review-scripts/rtbridge" "$d/review-scripts/"; cp -r "$here/firmware/g474/core" "$d/firmware/g474/"
  cp -r "$here/rtcore/crates" "$here/rtcore/testdata" "$here/rtcore/Cargo.toml" "$here/rtcore/Cargo.lock" "$d/rtcore/"
  e=$d/rtcore/crates/sp2-core/src/engine
  sed -i 's/PoseFilter::with_spacing_window(least, greatest)/{ let _ = (least, greatest); PoseFilter::new() }/' "$e/tick.rs"
  [ $n = steady ] || sed -i 's/4500.0, 900.0, 900.0, 900.0\]/4500.0, 1800.0, 1800.0, 1800.0]/; s/^const QDD_BUDGET: f64 = 3600.0;/const QDD_BUDGET: f64 = 4900.0;/' "$e/modes.rs"
  (cd "$d/review-scripts/rtbridge" && cargo build --release -q)
  b=$d/review-scripts/rtbridge/target/release/rtbridge
  echo "== $n $b"; (cd "$here" && uv run python review-scripts/enginelag.py "$b")
done
