#!/bin/sh
# Research only (read-ct2). sh review/ct2/run.sh hold PART | test G1,G3 SEED | nudge BALL@x,y ...
set -eu
export SP2_NO_JOBDESK='cloud session: no jobdesk'
T=rtcore/crates/sp2-core/src/engine/tube.rs
PATH="$HOME/.cargo/bin:$PATH"; export PATH
at() { echo "AT $(date +%T) $*"; }
code() { if [ "$1" = was ]; then cp review/ct2/tube_was.rs $T; else git show "HEAD:$T" > $T; fi; uv run python review/ct2/probe.py $T; }
kind=$1; shift
at start
if [ "$kind" = hold ]; then
  for c in now was; do code $c; at "$c"; echo "CODE $c"; CT2_PART=$1 sh tools/rust-test.sh --release -p sp2-core --test zz_ct2 -- --nocapture > "$OUT/hold-$c.txt" 2>&1 || { tail -40 "$OUT/hold-$c.txt"; exit 1; }; grep '^ROW' "$OUT/hold-$c.txt" | tee "$OUT/rows-$c.txt"; grep -v '^CT2' "$OUT/hold-$c.txt" | tail -3; grep -c '^CT2 aimed' "$OUT/hold-$c.txt" || true; rm "$OUT/hold-$c.txt"; done
  at end; exit 0
fi
mkdir -p ct2-bin
for c in was now; do code $c; cargo build --release --locked --manifest-path rtcore/Cargo.toml -p sp2-daemon 2>&1 | tail -3; cp rtcore/target/release/sp2-daemon ct2-bin/$c; at "built $c"; done
cksum ct2-bin/*
git show "HEAD:$T" > $T
npm run -s delivery > /dev/null 2>&1 || at "delivery failed"
at delivery
uv run python review/ct2/emu.py "$OUT" "$kind" "$@"
at end
