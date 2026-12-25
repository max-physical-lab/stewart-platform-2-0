r() { sh tools/test-one.sh tests/test_ship.py > $OUT/$1.txt 2>&1; echo "$1 rc=$? $(tail -1 $OUT/$1.txt)"; grep -h '^FAILED' $OUT/$1.txt | cut -c1-140 | head -4; }
r clean
git show origin/main:tools/ship.sh > $OUT/main-ship.sh; cp tools/ship.sh $OUT/new-ship.sh
cmp -s $OUT/main-ship.sh $OUT/new-ship.sh && echo "main has it already: oldship is no mutant"
cp $OUT/main-ship.sh tools/ship.sh; r oldship
sed 's# "+refs/heads/cloud/green-[^"]*"##' $OUT/new-ship.sh > tools/ship.sh; git diff --quiet && echo "noverdicts NOT APPLIED"; r noverdicts
sed '/^\[ -d node_modules/d' $OUT/new-ship.sh > tools/ship.sh; git diff --quiet && echo "nonodecheck NOT APPLIED"; r nonodecheck
git checkout -q -- .
