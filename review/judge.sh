# sh review/judge.sh SRC WHAT...: runs WHAT with the core's sources of SRC (a sha, or `here`)
#   evo ARGS.. | adv FAMILY FROM COUNT | lag | mine FROM COUNT_PER_CORE | tests FILES..
set -u
export SP2_NO_JOBDESK='cloud session: no jobdesk'
src=$1; what=$2; shift 2
if [ "$src" != here ]; then git fetch -q origin "$src" 2>/dev/null; git checkout -q "$src" -- rtcore/crates/sp2-core/src || exit 9; fi
cd "$(dirname "$0")/budget-math" || exit 9
case $what in
evo | adv | lag | min | trans) cargo build --release --bins > "$OUT/build.txt" 2>&1 || { tail -30 "$OUT/build.txt"; exit 8; }
    "./target/release/$what" "$@" 2>/dev/null ;;
mine) cd ../..; T="sh tools/rust-test.sh --release -p sp2-core --test zz_cone"
    $T --no-run > "$OUT/build.txt" 2>&1 || exit 8
    for k in 0 1 2 3; do ZZ=$(($1 + k * $2)),$2 $T zz_run_cone -- --nocapture > "$OUT/$k.txt" 2>&1 & done; wait; grep -h "^in the cone\|^[0-9]* ran\|^[0-9]* seed" "$OUT"/[0-3].txt ;;
tests) cd ../..; for t in "$@"; do set -- "$@" --test "$t"; shift; done; sh tools/rust-test.sh --release -p sp2-core --no-fail-fast "$@" ;;
esac
