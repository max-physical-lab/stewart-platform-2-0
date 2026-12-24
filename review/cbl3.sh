# sh review/cbl3.sh COUNT NAME...: does a surviving mutant change what is sent? trans on this checkout's core and on each mutant's, the same seeds
set -u
export SP2_NO_JOBDESK='cloud session: no jobdesk'
n=$1; shift
D=review/budget-math; B=$OUT/../bins; mkdir -p "$B"
build() { (cd $D && cargo build --release --bin trans) >> "$OUT/build.txt" 2>&1 || { tail -30 "$OUT/build.txt"; exit 8; }; cp $D/target/release/trans "$B/$1"; }
F='into leave drop frames old:ends'
build h
for f in $F; do "$B/h" $f 5000 "$n" > /dev/null 2>&1; mv "$OUT/seeds.txt" "$B/h-$f.txt"; done
i=0
for m in "$@"; do
  i=$((i+1)); git checkout -q -- rtcore; uv run --no-project python review/mutants_trans.py apply "$m" > /dev/null 2>&1; git diff --quiet -- rtcore && { echo "NOT APPLIED $m"; continue; }
  build m$i
  for f in $F; do
    "$B/m$i" $f 5000 "$n" 2>&1 | tail -1 | cut -c1-330; mv "$OUT/seeds.txt" "$B/m-$f.txt"
    echo "MUTANT $m | $f | seeds that differ $(diff "$B/h-$f.txt" "$B/m-$f.txt" | grep -c '^>') of $n | trips h $(grep -c ' trip 1 ' "$B/h-$f.txt") m $(grep -c ' trip 1 ' "$B/m-$f.txt")"
    diff "$B/h-$f.txt" "$B/m-$f.txt" | sed -n 2,6p | cut -c1-260
  done
done
git checkout -q -- rtcore; rm -rf "$B"
