#!/bin/sh
# sh rr/gfr_states.sh [old] NAME...: the scenarios of tests/test_gfr_states_emu.py, four at a time; `old`: on the rules before the change.
export SP2_NO_JOBDESK='cloud session: no jobdesk'
npm run -s delivery > /dev/null 2>&1; echo "delivery $? $(date +%T)"
[ "$1" = old ] && { shift; cp rr/old/powerrules.py.txt host/safety/powerrules.py; cp rr/old/realsession.py.txt host/served/realsession.py; }
for n in "$@"; do echo "$n"; done | xargs -P4 -I{} sh -c 'uv run python -m pytest -q -s -p no:cacheprovider -m "" "tests/test_gfr_states_emu.py::test_state[{}]" > $OUT/{}.txt 2>&1; echo {} $? $(date +%T)'
