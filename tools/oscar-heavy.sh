#!/bin/sh
# sh tools/oscar-heavy.sh <command …>: the lane for heavy jobs (npm run space,
# the full suite, sims) on this laptop while felix is down. One at a time
# (lockf on /tmp/sp2-heavy.lock; a second waits, -k keeps the lock file) and
# SP2_WORKERS=4 unless set (space/cores.py), so the heavy job and the sessions
# sharing this machine do not freeze it. With felix up use tools/felix-run.sh.
exec lockf -k /tmp/sp2-heavy.lock env SP2_WORKERS="${SP2_WORKERS:-4}" "$@"
