#!/bin/sh
# two.sh OUT: hits on the way, hits at rest, and frames that do not show the ball: this tree's rule, then the one that believes a hit at the second frame
cd "$(dirname "$0")/../.."; O=$1; H=review-scripts/heldrev; export PYTHONPATH=.:$H
cp control/kfkernel.py /tmp/two.py; git show origin/cloud/heldnew-op:control/kfkernel.py > /tmp/three.py 2>/dev/null || git show HEAD~1:control/kfkernel.py > /tmp/three.py
for w in three two; do cp /tmp/$w.py control/kfkernel.py; uv run python $H/warm2.py > "$O/warm-$w.txt" 2>&1
for x in odds hits; do uv run python $H/$x.py "$O/$w-$x.json" > "$O/$w-$x.txt" 2>&1; echo "$w $x rc $?"; done
for x in cases realhops odd2 noisecases more; do echo $x; done | xargs -P 4 -I{} sh -c 'uv run python '$H'/$1.py > "$2/$3-$1.txt" 2>&1; echo "$3 $1 rc $?"' _ {} "$O" $w; done
