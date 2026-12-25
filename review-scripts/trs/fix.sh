. review-scripts/trs/tools.sh
export CARGO_PROFILE_TEST_OPT_LEVEL=1 CARGO_PROFILE_DEV_OPT_LEVEL=1
uv run --no-project --with tree-sitter --with tree-sitter-rust python review-scripts/trs/rsfix.py "$OUT" "$@" > $OUT/fix.txt 2>&1; rc=$?; tail -40 $OUT/fix.txt | cut -c1-600
[ $rc = 0 ] && BUDGET=${RUN_S:-60} uv run --no-project python review-scripts/trs/rskill.py "$OUT" 0 400
