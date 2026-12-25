#!/bin/sh
# two.sh OUT: hits, and frames that do not show the ball
cd "$(dirname "$0")/../.."; O=$1; H=review-scripts/heldrev; export PYTHONPATH=.:$H
uv run python $H/warm2.py > "$O/warm.txt" 2>&1; uv run python $H/hits.py "$O/hits.json" > "$O/hits.txt" 2>&1
for x in cases realhops odd2 noisecases; do echo $x; done | xargs -P 4 -I{} sh -c 'uv run python '$H'/{}.py > "'"$O"'/{}.txt" 2>&1; echo "{} rc $?"'
