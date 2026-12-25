# sh review/cbm/chain.sh SRC: the two streams that go farthest from the cone along the chain, their targets past the cap by more and less
set -u
for seed in 4 5; do
  g=$PWD/review/cbm/genes/gene-h4-chain-$seed.txt
  for past in 0 0.005 0.0099 0.0101 0.011 0.015 0.02 0.03 0.05 0.1 0.3 1; do
    PAST=$past sh review/cbm/cbm.sh "$1" hunt show chain "$g" quiet | sed "s/^/$1 seed $seed past $past mm: /; s/play:.*unver/unver/"
  done
done
sh review/cbm/cbm.sh "$1" hunt show chain "$PWD/review/cbm/genes/gene-h4-chain-5.txt" | tail -101 > "$OUT/chain5-$1.txt"
sh review/cbm/cbm.sh "$1" hunt show inst "$PWD/review/cbm/genes/gene-h3-inst-3.txt" | tail -101 > "$OUT/inst3-$1.txt"
sh review/cbm/cbm.sh "$1" hunt show play "$PWD/review/cbm/genes/gene-h5-play-1.txt" | tail -101 > "$OUT/play-$1.txt"
