"""The contacts the push itself makes: how far out the ball was when the push ended, how fast it went out, and the least way any law needs to stop it
at the tilt rate the law runs within: from a level plate at jerk j the speed v is gone after t = sqrt(2 v / j) and 2/3 v t of way (no delay counted).

    uv run python review-scripts/brakeroom.py RESULTS.json SET RUNS_PREFIX"""

import json
import math
import sys

import numpy as np

import rvbench as B

doc, name, prefix = json.load(open(sys.argv[1])), sys.argv[2], sys.argv[3]
for m in B.fair_starts(doc["results"][name]["moves"]):
    if not m["contact"]:
        continue
    z = np.load(f"{prefix}_{m['seed']}.npz")
    t, p, v = z["t"], z["pos"], z["vel"]
    T, (when, _) = z["t0"] + m["T"], B.shove_of(m["i"])
    k = int(np.searchsorted(t, T + when + 0.1))
    r = float(np.hypot(*p[k]))
    out = float(p[k] @ v[k]) / max(r, 1e-9)
    a = -z["cmd"][k][[3, 4]]
    need = 2 / 3 * max(out, 0.0) * math.sqrt(2 * max(out, 0.0) / float(z["w_cap"]))
    print(
        f"move {m['i']:3d} R {m['R']:3.0f} contact {m['t_contact']:.2f} s; push over at {when + 0.1:.2f} s: {r:5.1f} mm out, {out:5.0f} mm/s outward, "
        f"stops in {need:4.1f} mm at best, {B.EDGE_MM - r:5.1f} left{'  <- not to be held' if need > B.EDGE_MM - r and when + 0.1 < m['t_contact'] + 0.02 else ''}"
    )
