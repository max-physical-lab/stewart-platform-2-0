#!/bin/sh
# hands.sh OUT [more]: a hand that takes the ball away, and what a ball must go on teaching; `more`: the other cases too. As many at a time as there are cores.
cd "$(dirname "$0")/../.."; O=$1; H=review-scripts/heldrev; export PYTHONPATH=.:$H; mkdir -p "$O"
uv run python $H/warm2.py > "$O/warm.txt" 2>&1
for x in carry7 carry carry10 seeds honest realhops carry3 carry5 $2 $3 $4 $5 $6; do echo "$x"; done | xargs -P "$(nproc)" -I{} sh -c 'uv run python '$H'/{}.py > "'"$O"'/{}.txt" 2>&1; echo "{} rc $?"'
