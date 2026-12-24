#!/bin/sh
# sh review-scripts/rcalm1/run.sh mut FROM:TO | emu | odd FROM TO (the cases without a tape or late, seeds FROM to TO)
export SP2_NO_JOBDESK='cloud session: no jobdesk'
export PYTHONPATH=$PWD
some() { # FROM TO WHICH
  seq "$1" "$2" | xargs -P3 -I{} sh -c "RC_SEED={} uv run pytest -q -s -p no:cacheprovider -m 'not timing' tests/test_rcalm1_emu.py -k '$3' > $OUT/seed-{}.txt 2>&1 || true"
  grep -h -E '^[.F]*(==|--)|^     |passed|failed' "$OUT"/seed-*.txt
}
case $1 in
  mut) uv run python review-scripts/rcalm1/mutants.py "$2" ;;
  emu) some 1 3 test_cut ;;
  odd) some "$2" "$3" 'tape or late' ;;
esac
