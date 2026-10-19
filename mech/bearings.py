"""Output-shaft bearing loads vs crank extension e (mech/mech.py, design/mech.mjs):
the rod force F along the rod at the lower joint L; the outer and inner bearings,
span a, react its moment about the outer one: |R_in| = |m⟂|/a, R_out = −(F⟂ + R_in),
m = (L − O) × F; F·A the axial thrust."""

from __future__ import annotations

import math

import numpy as np

EXTENSIONS = (0, 5, 10, 20, 30, 40)  # mm, total crank extension


def _worst(rows) -> dict:
    return {"outerN": max(r[1] for r in rows), "innerN": max(r[0] for r in rows), "axialN": max(r[2] for r in rows)}


def bearings(rig: dict, samples: list, limit: float, built: float) -> list:
    """Per e: the worst (inner, outer, axial) bearing load under gravity and under the
    drive's torque limit (crank torque `limit`, N·m) over the samples; `built` = the
    extension the rig carries (its rod forces are the built rig's)."""
    out = []
    span = rig["legs"][0]["drive"]["supports"][1]["s"] - rig["legs"][0]["drive"]["supports"][0]["s"]
    for e in EXTENSIONS:
        def per(force):
            rows = []
            for i, leg in enumerate(rig["legs"]):
                inner, outer = leg["drive"]["supports"]
                A, a = np.asarray(leg["joints"][0]["dir"], float), outer["s"] - inner["s"]
                extra = e - built  # noqa: B023 (per() runs within this iteration); the crank moved out from where it is built
                O = np.asarray(leg["joints"][0]["point"], float) + (outer["s"] - extra) * A
                for s in samples:
                    arm = s["arms"][i]
                    F, r = arm["u"] * force(s, i), (arm["L"] - O) * 1e-3
                    m = np.cross(r, F)
                    mp, Fp = m - (m @ A) * A, F - (F @ A) * A
                    Rin = np.cross(mp, A) / (a * 1e-3)
                    rows.append((math.hypot(*Rin), math.hypot(*(Fp + Rin)), abs(float(F @ A))))
            return rows

        out.append({"e": e, "spanMm": span,
                    "gravity": _worst(per(lambda s, i: abs(s["g"][i] / s["arms"][i]["arm"]))),
                    "torqueLimit": _worst(per(lambda s, i: limit / abs(s["arms"][i]["arm"])))})
    return out
