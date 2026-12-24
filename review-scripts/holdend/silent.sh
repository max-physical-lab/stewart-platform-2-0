export SP2_NO_JOBDESK='cloud session: no jobdesk'
one() { RULE=$1 CABLE=$2 CAMERA=$3 uv run pytest -q -s -m '' -p no:cacheprovider tests/test_proof_silent.py > $OUT/$1-$2-$3-$4.txt 2>&1; echo "$1 $2 $3 $4 rc=$? $(grep -hE '^(BACK|NOT BACK|MOVES)' $OUT/$1-$2-$3-$4.txt | cut -c1-700 | tr '\n' ' ')"; }
if [ -n "$1" ]; then one $1; exit 0; fi
for n in 1 2; do for c in "old back emu" "new back emu" "new back emu-marks" "new back none" "new cut emu" "old cut emu"; do echo "$c $n"; done; done | xargs -P3 -I{} sh review-scripts/holdend/silent.sh "{}"
