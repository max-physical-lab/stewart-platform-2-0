#!/bin/sh
# sh tools/felix-state.sh: what the felix lane is waiting on, one line per fact. Read only. tools/felix-run.sh runs it on felix every
# SP2_FELIX_HEARTBEAT_S (600) while a run is alive, and when its `uv sync` does not finish (X25: a run wedged between two silent steps, and
# nothing named the one it was in). By hand it is the same: `sh tools/felix-state.sh` on felix.
#   queue <entry> submitter <pid> alive|DEAD  — a queue entry whose submitter is gone blocks nothing by itself, but names an orphan
#   admit.lock holders / uv cache lock holders — a holder that never lets go is the wedge
#   proc … — the uv, lockf and lane processes now, with their state (U: disk wait, S: sleeping)
d=${SP2_LANE_DIR:-/tmp/sp2-lane-gb}
echo "state $(date '+%Y-%m-%dT%H:%M:%S') lane dir $d"
for f in "$d"/queue/*; do
  [ -e "$f" ] || continue
  b=$(basename "$f")
  pid=$(echo "$b" | cut -d- -f2)
  if kill -0 "$pid" 2>/dev/null; then s=alive; else s=DEAD; fi
  echo "queue $b submitter $pid $s"
done
echo "admit.lock holders: $(lsof "$d/admit.lock" 2>/dev/null | tail -n +2 | wc -l | tr -d ' ')"
echo "uv cache lock holders: $(lsof "$HOME/.cache/uv/.lock" 2>/dev/null | tail -n +2 | wc -l | tr -d ' ')"
ps -axo pid,ppid,etime,stat,command | grep -E '[u]v (sync|run)|[l]ockf -k|[l]ane\.sh' | cut -c1-170 | sed 's/^/proc /'
# the keyed venvs (tools/felix-venv.sh, X25): venvs older than 7 days with no process running from them — REPORT ONLY, nothing is removed
here=$(cd "$(dirname "$0")" && pwd)
[ -f "$here/felix-venv.sh" ] && sh "$here/felix-venv.sh" gc "$HOME/.cache/sp2-venv" 7 2>/dev/null | sed 's/^/state /' || :
exit 0
