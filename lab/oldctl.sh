#!/bin/sh
# every way a recorded or typed `share` still reaches the law: what it says and its exit code
export SP2_NO_JOBDESK='cloud session: no jobdesk'
for c in "evals.pathlimits --ctl share=0.04" "evals.montecarlo -n 2 -j 1 --ctl share=0.04" "evals.balltests G --to 1 --runs 1 -j 1 --ctl share=0.04"; do
  echo "=== $c"; timeout 100 uv run python -m $c > /tmp/o 2>&1; echo "rc $?"; tail -4 /tmp/o | cut -c1-300
done
echo "=== hub"; uv run python - <<'PY'
from control.balancer import trial_overrides
try: trial_overrides("share=0.04")
except Exception as e: print(type(e).__name__, e)
PY
