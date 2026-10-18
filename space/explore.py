"""A random tree over the motion space (web/motion/explore.js): n walks, each
from a random node of the tree toward a random pose (a Gaussian step,
0.3–3× its scale), stopped where the space ends it. Coarse and uncertified
(scan-step meshes), but it goes where a climb's pattern search does not:
the nodes farthest for each of the 24 objectives (axis ±, crank ±) seed
climbs (space/reseed.py), and its crank angles are a witness for the crank
envelope. Deterministic in `seed` (the JS's generator, so the two trees start
alike; their walks' stops differ at TOL, so they part).
"""

from __future__ import annotations

import math

import numpy as np

from .space import SCAN

SPREAD = np.array([40, 40, 40, 15, 15, 15], float)  # mm, deg: one standard deviation at scale 1


def _rng(seed: int):
    s = seed & 0xFFFFFFFF

    def rnd() -> float:
        nonlocal s
        s = (s * 1664525 + 1013904223) & 0xFFFFFFFF
        return s / 2**32
    return rnd


def explore(space, n: int, seed: int, step: float = SCAN) -> dict:
    """-> {nodes: [{pose, crankDeg, parent}], best: indices of the best node per objective}."""
    rnd = _rng(seed)
    gauss = lambda: math.sqrt(-2 * math.log(rnd() + 1e-12)) * math.cos(2 * math.pi * rnd())  # noqa: E731
    P = space.platform()
    P.reset()
    crank = lambda: np.degrees(P.last_q()[:, 0])  # noqa: E731
    nodes, states = [{"pose": P.last(), "crankDeg": crank(), "parent": -1}], [P.save()]
    objectives = [(key, k, sign) for sign in (-1, 1) for k in range(6) for key in ("pose", "crankDeg")]
    best = [0] * len(objectives)
    for _ in range(n):
        frm, scale = math.floor(rnd() * len(nodes)), (0.3, 1, 3)[math.floor(rnd() * 3)]
        P.restore(states[frm])
        here = P.last()
        to = [x + gauss() * SPREAD[k] * scale * (1 if rnd() < 0.5 else 0.3) for k, x in enumerate(here)]
        r = space.segment(P, to, step=step)
        if not r["u"] > 0:
            continue
        nodes.append({"pose": P.last(), "crankDeg": crank(), "parent": frm})
        states.append(P.save())
        for o, (key, k, sign) in enumerate(objectives):
            if sign * nodes[-1][key][k] > sign * nodes[best[o]][key][k]:
                best[o] = len(nodes) - 1
    return {"nodes": nodes, "best": list(dict.fromkeys(best))}


def path_to(nodes: list, k: int) -> list:
    """The poses from zero to node k."""
    out = []
    while k >= 0:
        out.insert(0, nodes[k]["pose"])
        k = nodes[k]["parent"]
    return out
