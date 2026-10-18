"""A sim run's one-line summary (design/sim.mjs summary)."""

from __future__ import annotations

import math

import numpy as np


def summary(name: str, res: dict) -> dict:
    """Worst and RMS pose errors (target = the host's setpoint), crank error and rate,
    motor speed, the per-step torque statistics, gravity at the cranks; from t = 0."""
    L = [r for r in res["log"] if r["t"] >= 0]
    err = np.array([np.subtract(r["pose"], r["target"]) for r in L])
    q, qt, qd = (np.array([r[k] for r in L]) for k in ("q", "qTarget", "qd"))
    st, rate_max = res["stats"], float(np.abs(qd).max())
    return {
        "name": name,
        "poseErrMax": np.round(np.abs(err).max(0), 3).tolist(),
        # worst error vector norms: translation (mm), rotation (deg)
        "poseErrNormMax": [round(float(np.linalg.norm(err[:, k:k + 3], axis=1).max()), 3) for k in (0, 3)],
        "poseErrNormEnd": [round(float(np.linalg.norm(err[-1, k:k + 3])), 4) for k in (0, 3)],
        "crankErrMaxDeg": float(np.abs(q - qt).max()) * 180 / math.pi,
        "crankRateMax": round(rate_max, 3),
        "motorRpmMax": round(rate_max * res["ratio"] * 60 / (2 * math.pi)),
        "motorTorqueMax": round(st["peakTorque"], 4),  # over every plant step
        "driveLoadMax": round(st["peakLoad"], 3),  # peak |α_cmd|/ceiling(ω): 1 = saturated
        "torqueRateRms": round(st["torqueRateRms"], 1),  # N·m/s: chatter at the host rate
        "poseErrRms": np.round(np.sqrt((err ** 2).mean(0)), 4).tolist(),
        "torqueLimit": round(res["saturation"], 4),
        "gravityCrankMax": round(float(np.abs([r["gravity"] for r in L]).max()), 4),
    }

