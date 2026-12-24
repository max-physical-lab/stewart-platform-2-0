# sh review/cbl2.sh BASE FAMILY FROM COUNT [...]: trans on this checkout's core (h-) and on BASE's (b-), the same seeds, one after the other on all cores
set -u
export SP2_NO_JOBDESK='cloud session: no jobdesk'
base=$1; shift
D=review/budget-math; build() { (cd $D && cargo build --release --bin trans) >> "$OUT/build.txt" 2>&1 || { tail -30 "$OUT/build.txt"; exit 8; }; cp $D/target/release/trans "$OUT/../trans-$1"; }
build h; git fetch -q origin "$base" 2>/dev/null; git checkout -q "$base" -- rtcore/crates/sp2-core/src || exit 9; build b
while [ $# -gt 2 ]; do for x in h b; do echo "#### $x"; "$OUT/../trans-$x" "$1" "$2" "$3" 2>&1 | cut -c1-420; mv "$OUT/seeds.txt" "$OUT/$x-$(echo "$1" | tr : -)-$2.txt"; done; shift 3; done
rm -f "$OUT/../trans-h" "$OUT/../trans-b"
