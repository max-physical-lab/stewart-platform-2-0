"""Home: the pose the platform rests at between motions —
where it has the most room to tilt (roll and pitch: what a balanced ball and
an aimed camera need). The CAD pose, pose 0 ("zero"), is only the
coordinates' origin and the IK branch's reference. By the legs' three-fold
symmetry home is (0, 0, z0, 0, 0, 0) — measured, not assumed: bases off the
axis tilted less — with z0 maximizing the tilt cone: the largest t such
that every direction φ reaches the tilt t·(cos φ, sin φ) (roll, pitch) from
the base, walked through the motion space; among bases within TIE of the
best cone, the largest tilt area wins.
"""

from __future__ import annotations

import math

import numpy as np

DIRECTIONS = 24
TIE = 0.1  # deg of cone
REACH = 60.0  # deg: past every tilt the joints allow


def tilt(space, P, z0: float, directions: int = DIRECTIONS, xy=(0.0, 0.0)):
    """A generator -> {z0, cone, area, reach (deg per direction), worst: {phi,
    stop}}, P back at the base (also if abandoned after reaching it), or
    {z0, stop} if the base cannot be reached (P where that walk stopped)."""
    b = yield from space.walk(P, [xy[0], xy[1], z0, 0, 0, 0])
    if b["stop"]:
        return {"z0": z0, "stop": b["stop"]}
    s0, reach, worst = P.save(), [], {"t": math.inf}
    try:
        for i in range(directions):
            phi = 2 * math.pi * i / directions
            P.restore(s0)
            w = yield from space.walk(P, [xy[0], xy[1], z0, REACH * math.cos(phi), REACH * math.sin(phi), 0])
            t = float(np.hypot(w["pose"][3], w["pose"][4]))
            reach.append(t)
            if t < worst["t"]:
                worst = {"t": t, "phi": 360 * i / directions, "stop": w["stop"]}
            yield i
    finally:
        P.restore(s0)
    area = sum(t * t for t in reach) * math.pi / directions  # ∫ t²/2 dφ, deg²
    return {
        "z0": z0,
        "cone": worst["t"],
        "area": area,
        "reach": reach,
        "worst": {"phi": worst["phi"], "stop": worst["stop"]},
    }


def best(rows: list) -> dict:
    """The home among measured bases."""
    ok = [r for r in rows if "stop" not in r]
    if not ok:
        raise RuntimeError("home: no base reachable")
    top = max(r["cone"] for r in ok)
    tied = [r for r in ok if r["cone"] >= top - TIE]
    out = tied[0]
    for r in tied[1:]:
        if r["area"] > out["area"]:
            out = r
    return out
