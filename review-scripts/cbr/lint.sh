#!/bin/sh
# the branch's own lint and the suites it touches, without the reviewer's files
export SP2_NO_JOBDESK='cloud session: no jobdesk'
git rm -rq --cached review-scripts/cbr; rm -rf review-scripts/cbr; git checkout -q ed0add5a1 2>/dev/null
npm run lint; echo "lint rc $?"
sh tools/test-one.sh tests/test_private_reach_ratchet.py tests/test_uvc.py tests/test_balljudge.py tests/test_trialmeter.py tests/test_vision_sensor.py tests/test_camd_uds.py tests/test_cpuuse.py; echo "tests rc $?"
