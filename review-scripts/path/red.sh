#!/bin/sh
# sh review-scripts/path/red.sh OUT: this branch's tests on the code before it (branch three-modes): each file is to fail.
out=$1
git fetch -q origin three-modes || exit 2
git checkout -q FETCH_HEAD -- bench control evals host || exit 2
ok=0
for f in test_balance_reference test_pointplan test_balltests test_balljudge test_ballplay test_ballrun test_ball_ladder; do
  uv run pytest -q -p no:cacheprovider -m "not timing" "tests/$f.py" > "$out/$f.txt" 2>&1; rc=$?
  echo "$f rc $rc: $(tail -1 "$out/$f.txt")"
  [ $rc = 0 ] && ok=1
done
exit $ok
