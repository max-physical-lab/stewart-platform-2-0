#!/bin/sh
# the branch's own lint and the suites it touches, without the reviewer's files
export SP2_NO_JOBDESK='cloud session: no jobdesk'
# the mutants of the opening, before the reviewer files go
uv sync -q --frozen 2>/dev/null; UV_NO_SYNC=1 .venv/bin/python review-scripts/cbr/mutants.py quick 0/1 look-one-hole look-three-holes look-half-as-long look-twice-as-long look-hole-2 look-hole-1 look-hole-5 look-hole-6 look-gaps-from-first look-never look-inverted look-decodes look-every-rate look-no-rate look-only-above-120 open-not-closed open-once-more open-six-times open-says-nothing-at-the-end open-not-counted open-looks-before-exposure  | grep -v ^killed
git rm -rq --cached review-scripts/cbr; rm -rf review-scripts/cbr; git checkout -q f7153c77c1a2bf3ed54abab0b9d3a26e285bd528 2>/dev/null
npm run lint; echo "lint rc $?"
sh tools/test-one.sh tests/test_private_reach_ratchet.py tests/test_uvc.py tests/test_balljudge.py tests/test_trialmeter.py tests/test_vision_sensor.py tests/test_camd_uds.py tests/test_cpuuse.py; echo "tests rc $?"
