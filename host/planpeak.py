"""A planned move's report (16-motion-control M2a): each leg's peak crank speed over the move, the speed ceiling, and the limit
that binds the plan (host/plan.py `binding`: the rpm ceiling or the torque share). Sampled outside plan.py (in its closure) from
the plan's own pose path, through the crank angles (Dynamics.crank_q), so it is the plan's peak, not a model of it.
"""

from __future__ import annotations

import numpy as np

from balance.servo import RPM

SAMPLES = 401  # along the move (a 50 ms move: 0.125 ms apart; the peak is a smooth min-jerk one)


def report(dyn, plan, samples: int = SAMPLES) -> dict:
    """{"peak_dps": per-leg largest crank speed (deg/s), "ceiling_dps": the rpm ceiling per leg (deg/s), "binder": {"kind":
    "rpm" | "torque", "leg", "tau"} (None for a move of no length)}. A move leaving the workspace is a ValueError."""
    ceiling = float(np.degrees(dyn.rpm_max * RPM / dyn.drive["ratio"]))
    if not plan.T > 0:
        return {"peak_dps": [0.0] * 6, "ceiling_dps": round(ceiling, 2), "binder": None}
    ts = np.linspace(0.0, plan.T, samples)
    q = []
    for t in ts:
        qq = dyn.crank_q(plan(float(t)))
        if qq is None:
            raise ValueError(f"the planned move leaves the workspace at {t:.3f} s")
        q.append(qq)
    rate = np.gradient(np.asarray(q, float), ts, axis=0)
    peak = np.degrees(np.abs(rate).max(axis=0))
    b = plan.binding
    binder = None if b is None else {"kind": "rpm" if b["kind"] == "speed" else "torque", "leg": int(b["leg"]), "tau": float(b["tau"])}
    return {"peak_dps": [round(float(x), 2) for x in peak], "ceiling_dps": round(ceiling, 2), "binder": binder}
