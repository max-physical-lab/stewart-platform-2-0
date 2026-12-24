#!/bin/sh
# the line-a-second tests 40 times beside busy loops, and the three mutants of that line
export SP2_NO_JOBDESK='cloud session: no jobdesk'
uv sync -q --frozen 2>/dev/null; export UV_NO_SYNC=1
for i in 1 2 3 4; do (while :; do :; done) & busy="$busy $!"; done
seq 40 | xargs -P4 -I{} sh -c '.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_camd_uds.py -k second 2>&1 | tail -1'
kill $busy
.venv/bin/python review-scripts/cbr/mutants.py quick 0/1 second-counts-all second-longest-is-mean second-never-stops
