#!/bin/sh
# sh lab/omg.sh NOISE_PX LAWS TESTS SEEDS TRUTHS : one cloud line of the corner's price list, four runs at a time, a json line each into $OUT/r.jsonl (, between laws)
export SP2_NO_JOBDESK='cloud session: no jobdesk' OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 NOISE_PX="$1,$1" CONE=19.511
uv run --no-sync python lab/tilt.py "$(echo "$2" | tr ',:' ';,')" "$3" "$4" "$5" -j 4 -o "$OUT/r.jsonl" > /dev/null
grep -c '"ok"' "$OUT/r.jsonl"; grep '"error"' "$OUT/r.jsonl" | head -3; true
