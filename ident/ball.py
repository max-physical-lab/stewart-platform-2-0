"""The ball's contact law from the camera's arcs on a level, held plate (docs/bringup.md §5): the same fit that made
returning/law.json (returning/fit.py `fit`: e(v_n) per approach speed, then λ and μ on a grid), fed the camera's
measurements instead of the plant's state.

The plant fit reads each throw's spin; the camera cannot, so the ball goes in with none (a dropped ball, the
pitcher's throws: host/pitch.py) and the spin it leaves with is not used. v_in, v_out: the ballistic arcs' velocities
at the contact (host/restitution path: returning/restitution.py `_arc`), plate frame, m/s, plate at rest and level
(ident/calibrate.py first: a tilted plate puts its tilt into every rebound, host/level.py)."""

from __future__ import annotations

import numpy as np

from returning.fit import fit


def fit_law(name: str, v_in, v_out) -> dict:
    """returning/fit.py's record ({e_v, e_val, lam, mu, fit}) from n arcs pairs (n × 3 m/s, plate frame, z the normal)."""
    v_in, v_out = np.asarray(v_in, float), np.asarray(v_out, float)
    zero = [0.0, 0.0, 0.0]
    rows = [{"vn": float(round(-a[2], 1)), "vt": float(np.hypot(a[0], a[1])), "spin": 0.0, "v0": a.tolist(), "w0": zero,
             "v1": b.tolist(), "w1": zero} for a, b in zip(v_in, v_out)]
    return fit(name, rows)
