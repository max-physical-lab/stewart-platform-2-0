"""A sim run's one-line summary (design/sim.mjs summary) and the built plate's
design (design/variant.mjs currentDesign), which every sim file records:
mech/plots.py refuses a sim of another plate."""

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


def _wrap(x: float) -> float:
    return math.atan2(math.sin(x), math.cos(x))


def current_design(rig: dict) -> dict:
    """The built rig's (r, β), the same for every leg, its crank extension e and plate radius.
    Each leg's home gimbal center U on the plate: r = |U_xy|, β = its azimuth off the
    nearest pair azimuth (rig.platform.pairs), the pair taken by one leg on each side."""
    pairs, deg = rig["platform"].get("pairs"), math.pi / 180
    for k, why in (("crank_extension", rig.get("crank_extension")), ("radius", rig["platform"].get("radius")),
                   ("pairs", pairs)):
        if why is None:
            raise ValueError(f"rig.json has no {k}: run `npm run build`")
    legs = []
    for g in rig["legs"]:
        R, t = np.asarray(g["mount"]["R"], float).reshape(3, 3), np.asarray(g["mount"]["t"], float)
        U = R @ np.asarray(g["upper"], float) + t
        az = math.atan2(U[1], U[0])
        pair = min(pairs, key=lambda p: abs(_wrap(az - p * deg)))  # the first nearest, as the JS's reduce
        legs.append((math.hypot(U[0], U[1]), abs(_wrap(az - pair * deg)) / deg, pair, _wrap(az - pair * deg) > 0))
    for p in pairs:
        if sorted(side for *_, q, side in legs if q == p) != [False, True]:
            raise ValueError(f"pair {p}°: not one leg on each side (built β out of range?)")
    r, beta = legs[0][:2]
    if any(abs(x[0] - r) > 1e-6 or abs(x[1] - beta) > 1e-6 for x in legs):
        raise ValueError(f"legs disagree on the plate design: {[x[:2] for x in legs]}")
    return {"r": r, "beta": beta, "e": rig["crank_extension"], "radius": rig["platform"]["radius"]}
