"""Where the ball is after a balance trial that passed: `uv run python -m run1225.ballend SEED PORT` (agentbench round of 2026-12-25; not for main)."""

import math
import sys
import time

from evals.agentbench.hub import Hub
from evals.agentbench.unknown import make_unknown, setup_unknown

seed, port = int(sys.argv[1]), int(sys.argv[2])
case = make_unknown(seed)
t = case.truth
with Hub(port, 0.5, case.hub_args) as hub:
    setup_unknown(hub, case)
    hub.cli("sim", "place", f"xy={t['start'][0]},{t['start'][1]}")
    hub.cli("wait", "ball_at_rest", "--timeout", "20")
    got = hub.cli("mode", "balance", "--secs", "14", f"--at={t['at'][0]},{t['at'][1]}", "--record", t["name"])
    ok = ((got.get("result") or {}).get("trial") or {}).get("ok")
    rows, t0 = [got.get("state") or {}], None
    for _ in range(5):
        time.sleep(2.5)
        rows.append(hub.cli("status").get("state") or {})
    t0 = rows[0].get("t")
    out = []
    for r in rows:
        b = r.get("ball")
        out.append(f"+{r.get('t', 0) - (t0 or 0):.1f}s " + (f"{math.hypot(b[0], b[1]):.0f}mm {r.get('ball_mm_s')}mm/s" if b else f"no ball {r.get('ball_gone')}"))
    p = rows[0].get("pose") or [0] * 6
    print(f"seed {seed} {t['ball']} goal {t['at']} ok={ok} tilt {math.hypot(p[3], p[4]):.2f} deg | " + " | ".join(out), flush=True)
