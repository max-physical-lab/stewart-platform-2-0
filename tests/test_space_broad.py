"""space/nbbroad.py is the numpy broad phase it replaced: the same box bounds
bit for bit and the same candidate pairs, in order, at random poses, with
scalar and per-part pads, over all pairs and over a subset."""

import numpy as np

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


def test_reused_coal_queries_answer_as_fresh_ones():
    """space/collide.py reuses one request and result per thread: every pair's
    within, contacts and distance as with fresh ones, the hits among them."""
    import coal

    from space.collide import ALL
    from space.tritri import segments
    scene = load_scene()
    C, P = Collider(scene), Platform(scene.rig)
    st = C.placement.pose_state(P.solve([0, 0, 0, 30, 0, 0]))  # 10 collisions (and near pairs)
    R, t = C.placed(st)
    cand = C.candidates(R, t, 3.0)
    tf = C._transforms(R, t, cand)
    hits = segs = 0
    for n in cand:
        i, k, _, joint, _ = C.pairs[n]
        A, B = C.parts[i]["bvh"], C.parts[k]["bvh"]
        for margin in (0.0, 1.5, 3.0):
            req, res = coal.CollisionRequest(), coal.CollisionResult()
            req.security_margin, req.num_max_contacts, req.enable_contact = margin, 1, False
            coal.collide(A, tf[i], B, tf[k], req, res)
            assert C.within(i, k, tf, margin) == res.isCollision()
            hits += res.isCollision()
        req, res = coal.CollisionRequest(), coal.CollisionResult()
        req.num_max_contacts, req.enable_contact = ALL, False
        coal.collide(A, tf[i], B, tf[k], req, res)
        s, e = C.contacts(i, k, joint, R, t, st, tf)
        if res.isCollision():  # the old contacts() on the fresh result: the same segments
            cs = res.getContacts()
            Pa, Pb = C.parts[i], C.parts[k]
            Ta = Pa["V"][Pa["F"][[c.b1 for c in cs]]] @ R[i].T + t[i]
            Tb = Pb["V"][Pb["F"][[c.b2 for c in cs]]] @ R[k].T + t[k]
            s0, e0, hit = segments(Ta, Tb)
            s0, e0 = s0[hit], e0[hit]
            if joint >= 0 and len(s0):
                keep = ~(C.in_zone(s0, Pa["m"].leg, joint, st) & C.in_zone(e0, Pa["m"].leg, joint, st))
                s0, e0 = s0[keep], e0[keep]
            assert np.array_equal(s, s0) and np.array_equal(e, e0)
            segs += len(s)
        else:
            assert len(s) == 0
        dreq, dres = coal.DistanceRequest(), coal.DistanceResult()
        coal.distance(A, tf[i], B, tf[k], dreq, dres)
        d, pa, pb = C.distance(i, k, tf)
        assert d == dres.min_distance and np.array_equal(pa, dres.getNearestPoint1()) \
            and np.array_equal(pb, dres.getNearestPoint2())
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
