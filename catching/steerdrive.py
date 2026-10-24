"""The drives' torque under a steer plan (catching/steer.py _rates_ok, with the rate share): host/plan.py's budget.

At the samples crank_ok reads (MAX_JAC: evenly spread, and the fastest), the crank angles at s − EPS, s, s + EPS on the
plan's own paths (the heave, the slide and the tilt: three IK solves) give q̇ and q̈; the crank torque
τ = M·q̈ + g with M, g at home (host/dynamics.py: across the off-centre tilted poses M's diagonal moves −26…−4 %, so
home's is the larger: conservative there), and each drive's need per_torque·|τ| (motor rad/s²) must stay within its
ceiling's share min(a_max, p_max/ω) (host/plan.py Budget: TORQUE_SHARE of the fitted ceiling, the voltage limit at
speed). host/plan.py's chatter term (the F5 acc = 0 reference band, KV·KP·ω·(1/rate + spread)/2) is left out: at
Catch's heave speeds it alone reads ~3× the ceiling (800 mm/s: 31 900 against 10 900 rad/s²), which the plant's
drives do not show (the measured rows' loads). The touch's impulse is not in it (a ~1 ms spike the servo rides; the 8° trial's 45–112 ms
saturations sat on held tilts past R1, docs/catching-frontier.md §2), nor the plate's sag. Its work: 3·MAX_JAC IK
solves a check.
"""

from __future__ import annotations

from functools import lru_cache

import numpy as np

from host.delivery import RATE
from host.dynamics import Dynamics
from host.plan import budget

from .machine import assets, ik
from .slide import MAX_JAC

EPS = 1e-3  # s each way along the paths


@lru_cache(maxsize=1)
def _model():
    """(Budget, M, g) at home: built once a process (~0.5 ms the model; the budget reads servo.json, delivery.json)."""
    rig, ms = assets()
    dyn = Dynamics(rig)
    m = dyn.model(np.asarray(ms["home"]["pose"], float), np.zeros(6))
    return budget(dyn, float(RATE)), m["M"], m["g"]


def share(pose_at, ts: np.ndarray, rates: np.ndarray) -> float:
    """The largest drive share (1 = the budget's ceiling) at MAX_JAC of the times ts (evenly, and the fastest by the
    pose rates, crank_ok's samples) of the plan whose pose at time s is pose_at(s); inf where the IK fails."""
    n = len(ts)
    if not n:
        return 0.0
    B, M, g = _model()
    idx = np.unique(np.r_[np.linspace(0, n - 1, min(n, MAX_JAC)).round().astype(int),
                          np.argmax(np.linalg.norm(rates, axis=1))])
    J, worst = ik(), 0.0
    for i in idx:
        s = float(ts[i])
        try:
            qa, qb, qc = J.solve(pose_at(s - EPS)), J.solve(pose_at(s)), J.solve(pose_at(s + EPS))
        except ValueError:
            return float("inf")
        qd, qdd = (qc - qa) / (2 * EPS), (qa - 2 * qb + qc) / EPS ** 2
        need = B.per_torque * np.abs(M @ qdd + g)
        for a, w in zip(need, qd):
            worst = max(worst, B.share(float(a), abs(float(w))))
    return worst
