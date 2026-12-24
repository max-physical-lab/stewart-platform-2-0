#!/bin/sh
# sh review-scripts/path/same.sh OUT: modes G and H under the law of branch three-modes (before) and of this branch (after), bit for bit.
out=$1; at=$(dirname "$0")
git fetch -q origin three-modes || exit 2
[ "$(git merge-base HEAD FETCH_HEAD)" = "$(git rev-parse FETCH_HEAD)" ] || { echo "three-modes has moved on: $(git rev-parse FETCH_HEAD)"; exit 2; }
git show FETCH_HEAD:control/reference.py > "$at/oldref.py"
git show FETCH_HEAD:control/balancer.py | sed "s/from control.reference import check/from oldref import check/" > "$at/oldbal.py"
export PYTHONPATH=".:$at"
uv run python "$at/lawsame.py" > "$out/lawsame.txt" 2>&1; a=$?
uv run python "$at/same.py" > "$out/same.txt" 2>&1; b=$?
cat "$out/lawsame.txt" "$out/same.txt"
[ $a = 0 ] && [ $b = 0 ]
