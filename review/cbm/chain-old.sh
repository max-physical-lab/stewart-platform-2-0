# sh review/cbm/chain-old.sh SRC: the two streams that go farthest from the cone along the chain as they were found, on this tree and on SRC; then the search for such streams on SRC, same seeds, same time
set -u
for seed in 4 5; do
  g=$PWD/review/cbm/genes/gene-h4-chain-$seed.txt
  for src in "$1" 72584e65ded8682d16f9732ee28ee1df9b5cc680; do
    sh review/cbm/cbm.sh "$src" hunt show chain "$g" quiet | sed "s/^/$src seed $seed as found: /; s/play:.*unver/unver/"
  done
done
for seed in 4 5; do sh review/cbm/cbm.sh "$1" hunt chain 75 $seed; done
for g in h5-far-1 h6-far-6; do sh review/cbm/cbm.sh 72584e65ded8682d16f9732ee28ee1df9b5cc680 hunt show far "$PWD/review/cbm/genes/gene-$g.txt" quiet | sed "s/^/in the cone, own ruler, $g: /"; done
