#!/bin/sh
# Research only (read-ct2). sh review/ct2/run.sh prep | hold PART | test G1,G3 SEED | nudge BALL@x,y ...
set -eu
export SP2_NO_JOBDESK='cloud session: no jobdesk'
export SP2_PRODUCT_CACHE="$PWD/ct2-products"
T=rtcore/crates/sp2-core/src/engine/tube.rs
PATH="$HOME/.cargo/bin:$PATH"; export PATH
at() { echo "AT $(date +%T) $*"; }
code() { if [ "$1" = was ]; then cp review/ct2/tube_was.rs $T; else git show "HEAD:$T" > $T; fi; uv run python review/ct2/probe.py $T; }
hold() {
  for c in now was; do
    code $c; at "$c, part $1"; f="$OUT/hold-$1-$c.txt"
    CT2_PART=$1 sh tools/rust-test.sh --release -p sp2-core --test zz_ct2 -- --nocapture > "$f" 2>&1 || { tail -40 "$f"; exit 1; }
    grep '^ROW' "$f" > "$OUT/rows-$1-$c.txt"; grep '^TRIP' "$f" > "$OUT/trips-$1-$c.txt" || true; grep '^test result' "$f"; rm "$f"
  done
}
kind=$1; shift
at start
case $kind in
hold) hold "$1" ;;
prep)
  mkdir -p ct2-products
  uv run python -m host.session.delivery > "$OUT/delivery.txt" 2>&1 & d=$!
  hold 1; hold 2; at "holds"
  wait $d || { tail -20 "$OUT/delivery.txt"; exit 1; }
  tar czf "$OUT/products.tgz" ct2-products; ls -l "$OUT" ;;
*)
  git fetch -q origin review/run-ct2-prep && git show FETCH_HEAD:run-out/products.tgz | tar xz
  uv run python -m host.session.delivery; at delivery
  mkdir -p ct2-bin
  for c in was now; do code $c; cargo build --release --locked --manifest-path rtcore/Cargo.toml -p sp2-daemon 2>&1 | tail -1; cp rtcore/target/release/sp2-daemon ct2-bin/$c; done
  git show "HEAD:$T" > $T; cksum ct2-bin/*; at built
  uv run python review/ct2/emu.py "$OUT" "$kind" "$@" ;;
esac
at end
