#!/bin/sh
# all.sh OUT: every check of the law and the filter, four at a time
cd "$(dirname "$0")/../.."; O=$1; H=review-scripts/heldrev; export PYTHONPATH=.:$H
uv run python $H/warm2.py > "$O/warm.txt" 2>&1
for x in "cases" "round2" "past" "odd2" "level" "lies" "more" "noisecases" "nag" "ghost" "stand" "bounds golf" "bounds tennis" "fuzz" "pair" "hugev" "cost"; do echo "$x"; done | xargs -P 4 -I{} sh -c 'set -- {}; n=$(echo $* | tr " " -); uv run python '$H'/$1.py $2 > "'"$O"'/$n.txt" 2>&1; echo "$n rc $?"'
