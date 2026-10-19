#!/bin/sh
# sh tools/oscar-heavy.sh <command …>: the lane for heavy jobs (npm run space,
# the full suite, sims) on this laptop while felix is down. One at a time
# (lockf on /tmp/sp2-heavy.lock; a second waits, -k keeps the lock file). That
# is what keeps the job and the sessions sharing this machine from freezing it;
# SP2_WORKERS=4 unless set raises the worker cap above the default of 2
# (space/cores.py): the one heavy job is the only one running hot. A compound command
# goes in sh -c '…'. With felix up use tools/felix-run.sh.
[ $# -gt 0 ] || { echo "usage: sh tools/oscar-heavy.sh <command …>  (a && b: sh -c 'a && b')" >&2; exit 2; }
exec lockf -k /tmp/sp2-heavy.lock env SP2_WORKERS="${SP2_WORKERS:-4}" "$@"
