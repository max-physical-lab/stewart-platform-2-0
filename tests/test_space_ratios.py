"""Each quantity past second order by its own sources' ratio (space/error.py
ratios): a joint near a singularity sizes what lies past second order only
for what is read through it — the joints downstream of it, the bodies it
carries, the reach residuals computed from it (not those it is solved
from: their series stays smooth where its own does not) — and the sampled
ball agrees."""

from __future__ import annotations

import math

import numpy as np
import pytest

from space import nbfall, reach
from space.collide import Collider
from space.drift import Drift
from space.error import ERR, curves, fall, ratios, states
from core.angle import wrap
from space.nbfall import FORM, FORM_REACH
from space.oracle import ball
from space.platform import Platform
from space.scene import load_scene

RIGID = ERR["e"] / ERR["rho"]


def test_a_ratio_reaches_only_what_is_read_through_its_joint():
    c = np.zeros((6, 6, 3))
    c[..., 0], c[..., 1], c[..., 2] = 0.01, 0.0005, 0.05  # slope, curvature's share, ratio (rad)
    c[0, 5, 2], c[1, 3, 2], c[2, 1, 2] = 0.9, 0.8, 0.7  # L0 R3, L1 Rr, L2 Rc near a singularity
    c[3, :, 0] = 0.3  # L3's joints swing 0.3 rad each
    k = ratios(c, np.zeros((27, 6, 6)), ERR)
    assert np.allclose(k["joint"][0], [0.05] * 5 + [0.9])  # its own and those upstream
    assert np.allclose(k["joint"][1], [0.05] * 3 + [0.8] * 3) and np.allclose(k["joint"][2], [0.05] + [0.7] * 5)
    assert (k["reach"][:2] < 0.1).all()  # R3, Rr: solved from the residuals, not read through them
    assert (k["reach"][2, :2] < 0.1).all() and k["reach"][2, 2] == 0.7  # Rc: the gimbal's, read through it
    assert (k["body"][0, :5] < 0.1).all() and (k["body"][1, :3] < 0.1).all() and (k["body"][1, 3:5] == 0.8).all()
    assert (k["body"][:, 5] == RIGID).all()  # the mount: bolted to the plate
    assert k["body"][3, 0] >= 0.3 and k["body"][3, 4] >= 1.5  # at least the turn of the joints carrying it
    assert (k["reach"] >= RIGID).all()  # the residuals are read through the plate's turn


def test_each_part_takes_its_bodys_ratio():
    scene = load_scene()
    C = Collider(scene)
    st = C.placement.cad_state()
    ratio = np.arange(36, dtype=float).reshape(6, 6) / 100
    D = Drift(C).at_ball(st, np.stack([st.R] * 27), np.stack([st.t] * 27), ratio, RIGID)
    rr = dict(zip((p["name"] for p in C.parts), D.rr, strict=True))
    assert rr["legs/leg_3/crank/hub"] == ratio[3, 0] and rr["legs/leg_2/fork/half_a"] == ratio[2, 4]
    assert rr["legs/leg_5/rod_yoke/clamp_a"] == ratio[5, 3] and rr["legs/leg_1/mount/core"] == ratio[1, 5]
    assert all(v == RIGID for n, v in rr.items() if n.startswith("frame/") or not n.startswith("legs/"))


def test_a_legs_reach_is_sized_by_its_residuals_sources_and_the_ball_agrees():
    """Toward the JS's −x extreme (ada3de0) leg 5's gimbal nears its lock (Rr,
    R2, R3's ratios ≥ 0.45), which none of its reach residuals is read
    through: they get their upstream joints' ratios, and their sampled
    change over the ball stays within that fall."""
    P = Platform(load_scene().rig)
    # 1.195x the JS's extreme: with the 108.6 mm crank leg 5's gimbal nears its lock there (Rr, R2, R3's ratios 0.51-0.70, its
    # upstream joints' 0.58-0.60), not at 1.0x (0.03); from 1.197x the ratios pass 1 (the series diverges: no bound), 1.22x does
    # not close (12-01)
    q = np.array([-114.857, -33.536, -21.25, 0, 0, 0]) * 1.195
    assert all(P.solve(u * q).ok for u in np.linspace(0, 1, 300)[1:])
    X = states(P.last(), P.center, ERR)
    d = wrap(np.stack([r.q for r in P.solve_many(X)]) - P.last_q())
    c = curves(np.zeros((6, 6)), d)
    k = ratios(c, d, ERR)
    assert c[5, 3:, 2].min() > 0.45 and (k["reach"][5] < c[5, :, 2].max() - 0.05).all()
    x0, xs = reach.residuals(P, P.last()[None])[0], reach.residuals(P, ball(P.last(), P.center, ERR, 200)[0])
    bound = fall(x0, reach.residuals(P, X), k["reach"], FORM_REACH)
    assert np.isfinite(xs).all() and (np.abs(xs - x0).max(0) <= bound).all()


def test_the_fitted_form_peaks_where_a_square_root_enters_the_ball():
    """Past the geometric series G the sampled excess peaks near r = 1/2 (a
    √-type source's root enters the ball there) and falls past it: the tent
    multiplies G most there and leaves it alone toward r = 1 and r = 0."""
    lin, quad = 1.0, 0.2
    for form in (FORM, FORM_REACH):
        G = lambda r: (lin * r / 2 + quad) * r / (1 - r)
        f = {r: (nbfall.rest(lin, quad, r, form) - quad) / G(r) for r in (0.05, 0.2, 0.46, 0.55, 0.8, 0.95)}
        assert f[0.05] == pytest.approx(1) and f[0.95] == pytest.approx(1) and max(f, key=f.__getitem__) in (0.46, 0.55) and f[0.8] < f[0.55]
        assert max(f.values()) <= max(form) and nbfall.rest(lin, quad, 1.0, form) == math.inf
