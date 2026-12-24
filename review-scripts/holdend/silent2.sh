export SP2_NO_JOBDESK='cloud session: no jobdesk'
one() { RULE=$1 WHAT=$2 uv run pytest -q -s -m '' -p no:cacheprovider tests/test_proof_silent2.py > $OUT/$1-$2-$3.txt 2>&1; echo "$1 $2 $3 rc=$? $(grep -hE '^(BACK|NOT BACK|MOVES|STEPS|E  )' $OUT/$1-$2-$3.txt | cut -c1-260 | tr '\n' ' ')"; }
if [ -n "$1" ]; then one $1; exit 0; fi
{ for n in 1 2 3; do echo "new park $n"; echo "new camera $n"; done; for n in 1 2; do echo "old park $n"; echo "old supply $n"; done; for n in $(seq 1 18); do echo "new trace $n"; done; for n in $(seq 1 12); do echo "new control $n"; done; } | xargs -P3 -I{} sh review-scripts/holdend/silent2.sh "{}"
