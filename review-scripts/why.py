"""What a kept run (rvbench.py `keep`) did before each contact with the edge: the way in force, what it was planned from against the plant's truth,
the filter's error and the tilt. It names no cause: the one-part reruns do (REVIEW.md).

    uv run python review-scripts/why.py RESULTS.json SET RUNS_PREFIX"""

import json
import math
import sys
from pathlib import Path

import numpy as np


def at(z, key, t):
    return z[key][min(int(np.searchsorted(z["t"], t)), len(z["t"]) - 1)]


def explain(z, m) -> dict:
    tc = float(z["t0"]) + m["T"] + m["t_contact"]
    ways = z["ways"][z["ways"][:, 0] <= tc]
    law = z["law"]
    w = ways[-1]
    t0 = w[0]
    i, k = np.searchsorted(law[:, 0], t0), min(np.searchsorted(law[:, 0], tc), len(law) - 1)
    dt = 0.01
    v0, v1 = at(z, "vel", t0 - dt), at(z, "vel", t0 + dt)
    truth_a = (v1 - v0) / (2 * dt)
    seg = law[i : k + 1]
    return {
        "i": m["i"],
        "R": m["R"],
        "contact_s": m["t_contact"],
        "way_planned_s": round(t0 - float(z["t0"]) - m["T"], 3),
        "way_from_pos": np.round(w[3:5], 1).tolist(),
        "way_from_vel": np.round(w[5:7], 0).tolist(),
        "true_vel": np.round(at(z, "vel", t0), 0).tolist(),
        "way_from_acc": np.round(w[7:9], 0).tolist(),
        "tilt_acc": np.round(law[i, 9:11], 0).tolist(),
        "bias": np.round(law[i, 5:7], 0).tolist(),
        "true_acc": np.round(truth_a, 0).tolist(),
        "way_peak_mm": None if math.isnan(w[2]) else round(w[2]),
        "way_ends_s": None if math.isnan(w[1]) else round(w[1], 2),
        "way_at_contact": np.round(law[k, 7:9], 0).tolist(),
        "ball_at_contact": m["at"],
        "at_cap_share": round(float((np.hypot(seg[:, 9], seg[:, 10]) > 0.98 * z["a_cap"]).mean()), 2),
        "est_err_max_mm": round(float(np.nanmax(np.hypot(*(np.array([at(z, "pos", t) for t in seg[::8, 0]]) - seg[::8, 1:3]).T))), 1),
    }


if __name__ == "__main__":
    res, name, prefix = json.loads(Path(sys.argv[1]).read_text())["results"], sys.argv[2], sys.argv[3]
    for m in res[name]["moves"]:
        if m["contact"]:
            print(json.dumps(explain(np.load(f"{prefix}_{m['seed']}.npz"), m)))
