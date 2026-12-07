"""The operational error on the meshes (ce37fe91^:tests/error.test.mjs ported, live on
space/drift.py and space/space.py): a pose the machine admits has every
extreme of its ball in the design space, whichever collider judges it; two
parts close in over the ball by at most their bound; the slab along the
closest points bounds the distance at every state of the ball. Needs the
built assets (`npm run assets`)."""

import coal
import numpy as np
import pytest

from space import nbgeom as nb
from space.collide import CLEAR, Collider
from space.drift import Drift
from space.error import ERR, slack
from kin.crank import euler_of
from space.legkin import pose_T
from core.rot import rot
from space.limits import Limits
from space.scene import load_scene
from space.space import Space

BASES = [[0, 0, 0, 0, 0, 0], [0, -15, 0, 0, 0, 0], [10, -5, 20, 3, -4, 8], [0, 0, 30, -12, 6, 0]]


@pytest.fixture(scope="module")
def tw(joint_limits_json):
    scene = load_scene()
    C = Collider(scene)
    limits = Limits(joint_limits_json, scene.rig, scene.catalog)
    return {
        "scene": scene,
        "rig": scene.rig,
        "C": C,
        "limits": limits,
        "space": Space(scene.rig, C, limits),
        "machine": Space(scene.rig, C, limits, err=ERR),
        "center": np.asarray(scene.rig["platform"]["center"], float),
    }


def in_ball(rng, pose, center):
    """A pose of the error ball around `pose`: λ of it a translation, the rest a rotation about the center."""
    unit = lambda: (lambda v: v / np.linalg.norm(v))(rng.uniform(-1, 1, 3))
    lam = float(round(rng.uniform())) if rng.uniform() < 0.3 else rng.uniform()
    d, w = unit(), unit()
    R = rot(w, (1 - lam) * ERR["e"] / ERR["rho"]) @ pose_T(pose, center)[0]
    return np.concatenate([np.asarray(pose[:3], float) + lam * ERR["e"] * d, euler_of(R)])


def closest(C, st, i, k):
    """Mesh distance of parts i and k at a placement state, and the unit vector
    from i's closest point to k's in i's CAD frame (None at a contact)."""
    R, t = C.placed(st)
    d, pa, pb = C.distance(i, k, {i: coal.Transform3s(R[i], t[i]), k: coal.Transform3s(R[k], t[k])})
    v = pb - pa
    return d, (R[i].T @ (v / np.linalg.norm(v)) if d > 0 and np.linalg.norm(v) > 1e-9 else None)


def bound(D, i, k, base):
    """How far parts i and k can close in over D's ball (mm): k held in i's frame (its pieces near i), i in
    k's, or both carried in the world, whichever is least (the pieces' bound of space/nbscreen.py)."""
    R, t = D.rel(i, k)
    (Ri, ti), rr = nb.inverse(R, t), float(max(D.rr[i], D.rr[k]))
    return min(D.pad[i] + D.pad[k], nb.within(D.pc, D.pr, D.pn, i, k, R, t, base, rr), nb.within(D.pc, D.pr, D.pn, k, i, Ri, ti, base, rr))


def at_base(tw, base):
    """The machine at `base` -> (P, its state, the ball's reports, a Drift ready there)."""
    m, C = tw["machine"], tw["C"]
    P = m.platform()
    assert m.segment(P, base, meshes=False)["stop"] is None, base
    s = slack(P, ERR)
    st = C.placement.pose_state(P.solve(P.last()))
    return P, st, s["ball"], tw["drift"].at_ball(st, *C.placement.ball_states(s["ball"]), s["ratio"], s["rigid"])


@pytest.fixture(scope="module")
def near(tw):
    """Per base, the mesh pairs no joint's table decides within 8 mm there: (n, i, k, d0)."""
    C = tw["C"]
    tw["drift"] = Drift(C)
    out = []
    for base in BASES:
        _, st, _, _ = at_base(tw, base)
        R, t = C.placed(st)
        rows = []
        for n in C.candidates(R, t, 8.0):  # box gap < 8 mm: a superset of the pairs within 8 mm
            i, k, kind, joint, partner = C.pairs[n]
            if kind == "mount-mount" or joint >= 0 or partner:
                continue
            d = closest(C, st, i, k)[0]
            if d < 8:
                rows.append((n, i, k, d))
        out.append(rows)
    return out


def test_a_pose_the_machine_admits_has_every_extreme_of_its_ball_in_the_design_space(tw):
    """Along −y up to the machine's boundary: each pose admitted, by a space on
    a fresh collider too (its own memory: the verdict must not depend on what
    was seen before), and each of its twelve extremes clear of the design's
    clearance; past the boundary, refused without the memo too."""
    m, C = tw["machine"], tw["C"]
    far = m.segment(m.platform(), [0, -2 * tw["rig"]["platform"]["radius"], 0, 0, 0, 0])  # a target beyond any boundary the rig allows
    assert far["stop"], "the walk along −y reaches no boundary"
    ym = far["pose"][1]
    alone = Space(tw["rig"], Collider(tw["scene"]), tw["limits"], err=ERR)
    for y in [0, -10, -20, -30, -38, ym + 0.5, ym + 0.05]:
        P, pose = m.platform(), np.array([0, y, 0, 0, 0, 0], float)
        m.segment(P, pose)
        assert m.check(P, pose)["stop"] is None, y
        assert alone.check(alone.platform(), pose)["stop"] is None, f"{y}, without the memo"
        for r in slack(P, ERR)["ball"][:12]:
            assert r.ok and m.prober.probe(C.placement.pose_state(r), CLEAR, tw["limits"]) is None, f"{y}: an extreme"
    assert alone.check(alone.platform(), [0, ym - 0.5, 0, 0, 0, 0])["stop"], "past it: refused without the memo too"


def test_two_parts_close_in_over_the_ball_by_at_most_their_bound(tw, near):
    """Safe, and tighter than both whole parts carried in the world; blind to direction, so loose."""
    C, rng = tw["C"], np.random.default_rng(7)
    checked = below = 0
    for base, rows in zip(BASES, near, strict=True):
        assert len(rows) >= 5, f"{base}: {len(rows)} near pairs"
        P, _, _, D = at_base(tw, base)
        s0 = P.save()
        for _ in range(12):
            P.restore(s0)
            r = P.solve(in_ball(rng, base, tw["center"]))
            assert r.ok
            st1 = C.placement.pose_state(r)
            for _, i, k, d0 in rows:
                b = bound(D, i, k, d0)  # the gap d0 kept to within b
                closed = d0 - closest(C, st1, i, k)[0]
                assert closed <= b * 1.05 + 1e-3, (C.names[i], C.names[k], base, closed, b)
                assert b <= D.pad[i] + D.pad[k] + 1e-9
                below += b < D.pad[i] + D.pad[k] - 0.1
                checked += 1
    assert below > checked / 4, f"{below} of {checked} below the pads"


def test_the_slab_along_the_closest_points_bounds_the_distance_over_the_ball(tw, near):
    """At every state of the ball the distance is at least the slab's lower
    bound; where the slab is as close as the distance, sampled poses close in
    by no more than its closure, and by a fair share of it (not loose)."""
    C, rng = tw["C"], np.random.default_rng(11)
    pairs = tight = 0
    ratio = 0.0
    for base, rows in zip(BASES, near, strict=True):
        P, st, ball, D = at_base(tw, base)
        states, s0 = [C.placement.pose_state(r) for r in ball], P.save()
        for _, i, k, _ in rows:
            d, axis = closest(C, st, i, k)
            if axis is None:
                continue
            gap, low = D.slab(i, k, axis)
            pairs += 1
            assert gap <= d + 1e-6, (C.names[i], C.names[k], gap, d)
            for s in states:  # a fixed axis: at each state the distance is at least the slab there, ≥ low
                assert closest(C, s, i, k)[0] >= low - 1e-6, (C.names[i], C.names[k], base)
            if d - gap > 0.01:
                continue  # a loose slab: the probe takes the meshes' closure instead
            tight += 1
            closure = gap - low
            for _ in range(12):
                P.restore(s0)
                closed = d - closest(C, C.placement.pose_state(P.solve(in_ball(rng, base, tw["center"]))), i, k)[0]
                assert closed <= closure * 1.05 + 1e-3, (C.names[i], C.names[k], closed, closure)
                if closure > 0.02:
                    ratio = max(ratio, closed / closure)
    assert tight > pairs / 2, f"{tight} of {pairs} near pairs have a slab as close as their distance"
    assert ratio > 0.4, f"the slab's closure is the gap's: sampled poses close at most {ratio} of it"
