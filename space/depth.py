"""How deep two parts are into each other (Space.report's signed d, host/wayout.py).

The deepest vertex of either part that lies inside the other (winding number,
space/nbgeom.py) and outside the bearing zone of their joint, to the other's
surface, among the vertices within REACH of their intersection; 0 if they
only touch or are apart. A lower bound of the penetration depth, and
monotone only while it is shallow: the distance to the other's surface tops
out at half a thin part's thickness and falls past it (clamp_a × end_plate_a
pressed down: 1.47 mm at z −24, 2.33 at −26, 1.16 at −36), and two faces
crossing with no vertex inside read 0 (motor_block × rod: 0.38 mm at z −28,
0 from −30). host/wayout.py therefore ratchets it only within SEPARATE
samples of a start's contact. Not coal's contact depth: its EPA on two
crossing flat triangles is ill-conditioned (16.8 mm for parts 0.3 mm into
each other). ~15 ms a pair (oscar, idle) to ~100 ms (loaded, long
intersections): a pair's vertices near the intersection × the other's faces.
"""

from __future__ import annotations

import coal
import numpy as np

from . import nbgeom

REACH = 10.0  # mm around two parts' intersection where a vertex inside is looked for
_POINT = coal.Sphere(1e-9)


def depth(C, state, n: int) -> float:
    """Pair n of collider C at a placement state -> mm (≥ 0)."""
    i, k, _, joint, _ = C.pairs[n]
    R, t = C.placed(state)
    tf = [None] * len(R)
    tf[i], tf[k] = coal.Transform3s(R[i], t[i]), coal.Transform3s(R[k], t[k])
    s, e = C.contacts(i, k, joint, R, t, state, tf)  # outside the bearing zone already
    if not len(s):
        return 0.0
    lo, hi = np.minimum(s, e).min(0) - REACH, np.maximum(s, e).max(0) + REACH
    out = 0.0
    for x, y in ((i, k), (k, i)):
        X, Y = C.parts[x], C.parts[y]
        v = X["V"] @ R[x].T + t[x]
        v = v[((v >= lo) & (v <= hi)).all(1)]
        if joint >= 0 and len(v):  # a designed overlap at the bearing is no depth
            v = v[~C.in_zone(v, C.parts[i]["m"].leg, joint, state)]
        if not len(v):
            continue
        w = np.empty(len(v))
        nbgeom.winding(np.ascontiguousarray((v - t[y]) @ R[y]), Y["V"], Y["F"], w)  # in y's frame
        for p in v[w > 0.5]:
            req, res = coal.DistanceRequest(), coal.DistanceResult()
            coal.distance(_POINT, coal.Transform3s(np.eye(3), p), Y["bvh"], tf[y], req, res)
            out = max(out, abs(res.min_distance))  # inside a surface mesh: the unsigned distance to it
    return out
