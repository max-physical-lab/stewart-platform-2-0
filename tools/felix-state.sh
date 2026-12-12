#!/bin/sh
# sh tools/felix-state.sh: what a run on felix is waiting on, one line per fact. Read only. tools/felix-run.sh runs it on felix every
# SP2_FELIX_HEARTBEAT_S (600) while a run is alive, and when its `uv sync` does not finish (a run wedged between two silent steps, and
# nothing named the one it was in). By hand it is the same: `sh tools/felix-state.sh` on felix.
#   the board (jobdesk)   : every running and waiting job, with why it waits
#   uv cache lock holders : a holder that never lets go is the wedge
#   proc ...              : the uv and lockf processes now, with their state (U: disk wait, S: sleeping)
echo "state $(date '+%Y-%m-%dT%H:%M:%S')"
"${SP2_JOBDESK:-$HOME/.local/bin/jobdesk}" board --local 2>&1  # what runs here and why anything waits
echo "uv cache lock holders: $(lsof "$HOME/.cache/uv/.lock" 2>/dev/null | tail -n +2 | wc -l | tr -d ' ')"
ps -axo pid,ppid,etime,stat,command | grep -E '[u]v (sync|run)|[l]ockf -k' | cut -c1-170 | sed 's/^/proc /'
# the keyed venvs (tools/felix-venv.sh): the ones the next gc would remove (this dump is read only: --report)
here=$(cd "$(dirname "$0")" && pwd)
[ -f "$here/felix-venv.sh" ] && sh "$here/felix-venv.sh" gc "$HOME/.cache/sp2-venv" 2 --report 2>/dev/null | sed 's/^/state /' || :
exit 0
