#!/bin/sh
# sh review-scripts/rcalm1/run.sh mut FROM:TO | emu
export SP2_NO_JOBDESK='cloud session: no jobdesk'
export PYTHONPATH=$PWD
case $1 in
  mut) uv run python review-scripts/rcalm1/mutants.py "$2" ;;
  emu) uv run pytest -q -s -p no:cacheprovider -m 'not timing' tests/test_rcalm1_emu.py ;;
esac
