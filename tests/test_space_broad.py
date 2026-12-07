"""space/nbbroad.py is the numpy broad phase it replaced: the same box bounds
bit for bit and the same candidate pairs, in order, at random poses, with
scalar and per-part pads, over all pairs and over a subset."""

import numpy as np
import pytest

from space.collide import Collider
from space.tracked_platform import Platform
from space.scene import load_scene


def _reference(C, R, t, margin, pad=None, among=None):
    """Collider.boxes and candidates in numpy (space/collide.py at 4c619b8)."""
    w = np.einsum("pij,pcj->pci", R, C.corners) + t[:, None]
    p = np.broadcast_to(np.asarray(margin / 2 + (0 if pad is None else pad), float), (len(w),))[:, None]
    lo, hi = w.min(1) - p, w.max(1) + p
    n = np.arange(len(C.pairs)) if among is None else np.asarray(among, int)
    I, K = C.I[n], C.K[n]
    return lo, hi, n[((lo[I] <= hi[K]) & (lo[K] <= hi[I])).all(1)]


def test_the_compiled_broad_phase_is_the_numpy_one():
    scene = load_scene()
    C, P = Collider(scene), Platform(scene.rig)
    rng = np.random.default_rng(5)
    subset = np.flatnonzero(~C.mount & (C.joint < 0))
    seen = 0
    for n in range(300):
        P.reset()
        r = P.solve(rng.uniform(-1, 1, 6) * [40, 40, 40, 15, 15, 30])
        if not r.ok:
            continue
        seen += 1
        R, t = C.placed(C.placement.pose_state(r))
        pad = rng.uniform(0, 2, len(R)) if n % 2 else None
        among = subset if n % 3 else None
        lo, hi, want = _reference(C, R, t, 1.5, pad, among)
        got_lo, got_hi = C.boxes(R, t, 0.75 + (0 if pad is None else pad))
        assert np.array_equal(got_lo, lo) and np.array_equal(got_hi, hi), n
        assert np.array_equal(C.candidates(R, t, 1.5, pad=pad, among=among), want), n
    assert seen > 200


def test_the_compiled_mesh_queries_answer_as_coal_did():
    """space/collide.py's within, contacts and distance (compiled: space/nbmesh.py) at a pose with 10 collisions and near pairs, pair by pair:
    the same booleans, the same contact segments, the same distance and nearest points as coal's (tests/coal_oracle.py)."""
    from tests.coal_oracle import CoalMeshes

    scene = load_scene()
    C, P = Collider(scene), Platform(scene.rig)
    st = C.placement.pose_state(P.solve([0, 0, 0, 30, 0, 0]))
    R, t = C.placed(st)
    oracle = CoalMeshes(C)
    hits = segs = 0
    for n in C.candidates(R, t, 3.0):
        i, k, _, joint, _ = C.pairs[n]
        for margin in (0.0, 1.5, 3.0):
            want = oracle.within(i, k, R, t, margin)
            assert C.within(i, k, R, t, margin) == want, (n, margin)
            hits += want
        s, e = C.contacts(i, k, joint, R, t, st)
        s0, e0 = oracle.contacts(i, k, joint, R, t, st)
        assert (
            len(s) == len(s0)
            and np.allclose(s[np.lexsort(s.T)], s0[np.lexsort(s0.T)], atol=1e-9)
            and np.allclose(e[np.lexsort(s.T)], e0[np.lexsort(s0.T)], atol=1e-9)
        ), n
        segs += len(s)
        c, ca, cb = oracle.distance(i, k, R, t)
        d, pa, pb = C.distance(i, k, R, t)
        assert (d <= 1e-9 and c <= 1e-9) or d == pytest.approx(c, abs=1e-7), (n, d, c)
        if c > 1e-9:
            assert np.linalg.norm(pa - pb) == pytest.approx(d, abs=1e-7)
    assert hits > 10 and segs > 0


def test_the_slot_pass_drops_no_pair():
    """nbbroad.boxed with the slots' boxes first (space/probe.py's) gives the pairs the part-by-part test gives
    (one slot for every part: each pair tested, in `among`'s order), at random poses with per-part pads."""
    from space.nbbroad import Grouped, boxed

    scene = load_scene()
    C, P = Collider(scene), Platform(scene.rig)
    rng = np.random.default_rng(9)
    among = np.flatnonzero(~C.mount & (C.joint < 0)).astype(np.int64)
    slots, flat = Grouped(C.slot, C.I, C.K, among), Grouped(np.zeros_like(C.slot), C.I, C.K, among)
    out_a, out_b = np.empty(len(among), np.int64), np.empty(len(among), np.int64)
    seen = 0
    for _ in range(200):
        P.reset()
        r = P.solve(rng.uniform(-1, 1, 6) * [40, 40, 40, 15, 15, 30])
        if not r.ok:
            continue
        R, t = C.placed(C.placement.pose_state(r))
        R, t, grow = np.ascontiguousarray(R), np.ascontiguousarray(t), rng.uniform(0.75, 4, len(R))
        a = boxed(R, t, C.corners, grow, C.I, C.K, out_a, *slots.args)
        b = boxed(R, t, C.corners, grow, C.I, C.K, out_b, *flat.args)
        assert a == b and np.array_equal(out_a[:a], out_b[:b]) and a > 0
        seen += 1
    assert seen > 100
