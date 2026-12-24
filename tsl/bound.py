"""LAB. Is the sampled bound a bound? On a fine grid of the cone, every leg: the crank's greatest speed at the law's own rate there, and the most acceleration a step of the shaper
gives it (J·2ωR + H·R²), on every ball, CAD's legs and legs off by what a calibration finds."""
import json, math, sys
import numpy as np
from laws import *
from control.ctlkernel import tilt_poses
from kin import mech

A_G = 4398.2
out = open(sys.argv[1], "w")
seeds = int(sys.argv[2])
IK0 = ik_doc()


def fine(ik, base, law, rings=80, spokes=720):
    h = 1e-3 * law.a_cap
    r = (law.a_cap - 2 * h) * np.arange(rings + 1) / rings
    phi = 2 * np.pi * (np.arange(spokes) + 0.37) / spokes
    grid = r[:, None, None] * np.stack([np.cos(phi), np.sin(phi)], 1)
    st = np.array([(0, 0), (-1, 0), (1, 0), (0, -1), (0, 1), (1, 1), (1, -1), (-1, 1), (-1, -1)], float)
    a = (grid[:, :, None, :] + h * st).reshape(-1, 2)
    P = np.empty((len(a), 6))
    tilt_poses(a, float(law.k), float(law.cone), np.ascontiguousarray(law.c), P)
    q, ok = ik.reach_many(np.asarray(base) + P)
    assert ok.all()
    q = np.degrees(q).reshape(rings + 1, spokes, 9, -1)
    q0, x0, x1, y0, y1, pp, pm, mp, mm = np.moveaxis(q, 2, 0)
    dx, dy = (x1 - x0) / (2 * h), (y1 - y0) / (2 * h)
    hxx, hyy, hxy = (x1 - 2 * q0 + x0) / h**2, (y1 - 2 * q0 + y0) / h**2, (pp - pm - mp + mm) / (4 * h**2)
    J = np.hypot(dx, dy).max((1, 2))
    H = (np.abs((hxx + hyy) / 2) + np.sqrt(((hxx - hyy) / 2) ** 2 + hxy**2)).max((1, 2))
    # the daemon counts each axis whole (crank_check.rs too_fast, limits.rs gains): the most of any one leg per axis, over the cone
    return r, J, H


def row(which, ball, level, ik, name):
    cone, base, cap = base_of(ball, level)
    law = law_of(which, ball, base, cap, ik)
    L = law.limits
    r, J, H = fine(ik, base, law)
    # the law standing at |a| = r reads its rate there; a step carries it at most rate[0]·h on, h ≤ 1/ω; the crank's gain is that of any pose on the way
    R = np.array([L.rate_at(x, 0.0) for x in r])
    v = (J * R).max()
    acc = (J * 2 * L.omega * R + H * R**2).max()
    # a whole late step: from r to r + R·h with the rate read for it
    late = 0.0
    for hh in (0.0055, 0.011, 0.0165, 0.022, 0.0275, 1 / L.omega):
        for i, x in enumerate(r):
            rr = L.rate_at(x, hh)
            j = np.searchsorted(r, min(x + rr * hh, r[-1]))
            late = max(late, J[: j + 1].max() * rr)
    sJ, sH = J.max() / L.J, H.max() / L.H
    out.write(json.dumps(dict(law=which, ball=ball, level=level, legs=name, omega=L.omega, rate0=math.degrees(L.rate[0] * (1 + law.k) / G_MM), rate1=math.degrees(L.rate[-1] * (1 + law.k) / G_MM), margin=L.margin,
                              v=v, v_late=late, acc=acc, J_of_bound=sJ, H_of_bound=sH)) + "\n")
    out.flush()


for which in ("old", "new"):
    for ball in RIGS:
        for level in ((0.0, 0.0), (0.757, -1.51), (-2.0, 1.0)):
            row(which, ball, level, IK0, "cad")
rng = np.random.default_rng(int(sys.argv[3]) if len(sys.argv) > 3 else 0)
for n in range(seeds):
    d = rng.normal(size=(6, 11)) * mech.SD * 1.5
    d[:, 5] = 0
    row("new", ("tennis", "golf", "pingpong")[n % 3], (0.757, -1.51), mech.ik_of(IK0, d), f"off {n}")
