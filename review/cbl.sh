# sh review/cbl.sh SRC FAMILY FROM COUNT [FAMILY FROM COUNT ...] | sh review/cbl.sh SRC trace FAMILY SEED [FAMILY SEED ...]: trans on the core's sources of SRC
set -u
export SP2_NO_JOBDESK='cloud session: no jobdesk'
src=$1; shift
if [ "$src" != here ]; then git fetch -q origin "$src" 2>/dev/null; git checkout -q "$src" -- rtcore/crates/sp2-core/src || exit 9; fi
cd review/budget-math && cargo build --release --bin trans > "$OUT/build.txt" 2>&1 || { tail -30 "$OUT/build.txt"; exit 8; }
if [ "$1" = trace ]; then shift; while [ $# -gt 1 ]; do ./target/release/trans "$1" "$2" 1 trace > "$OUT/trace-$1-$2.txt" 2>&1; tail -1 "$OUT/trace-$1-$2.txt" | cut -c1-300; shift 2; done; exit 0; fi
while [ $# -gt 2 ]; do ./target/release/trans "$1" "$2" "$3" 2>&1 | cut -c1-420; mv "$OUT/seeds.txt" "$OUT/seeds-$(echo "$1" | tr : -)-$2.txt"; shift 3; done
