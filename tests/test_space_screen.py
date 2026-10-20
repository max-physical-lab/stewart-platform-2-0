"""The compiled certificates are the Python chain's (space/nbscreen.py screen
against the chain Probe._test ran one call at a time, through nbgeom's own
kernels, on synthetic parts and balls): the same pairs handed to the meshes
with the same `more`, the same memory written. And the trees' early walk
decides as the full one (space/nbtree.py least: early < base iff full < base),
and a leaf pair that witnesses it (nbtree.witness) is one the walk would stop at."""

import math

import numpy as np

from space import nbfall, nbscreen, nbtree
from space import nbgeom as nb
from space.nbfall import NS

GILBERT = 40


def _rot(w):
    th = np.linalg.norm(w)
    if th == 0:
        return np.eye(3)
    k = w / th
    K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + math.sin(th) * K + (1 - math.cos(th)) * K @ K


def _chain(order, I, K, base, far, pad, rr, R, t, H, off, pc, pr, pn, seen_d, seen_ax, seen_R, seen_t):
    """The chain as probe.py _test ran it (5834cd7) -> [(position, more)] of the pairs it hands to the meshes."""
    out = []
    for at, n in enumerate(order):
        i, k, b, fa = I[n], K[n], float(base[at]), far[at]
        full = b + pad[i] + pad[k]
        if fa >= full:
            continue
        Rr, tr = nb.rel(R, t, i, k)
        r = float(max(rr[i], rr[k]))
        ax = seen_ax[n]
        s = nb.slab(H, off, i, k, np.asarray(ax, float), Rr, tr, r) if not np.isnan(ax[0]) else None
        if s and s[0] >= full:
            continue
        Ri, ti = nb.inverse(Rr, tr)
        more = min(pad[i] + pad[k], nb.within(pc, pr, pn, i, k, Rr, tr, b, r), nb.within(pc, pr, pn, k, i, Ri, ti, b, r))
        if fa >= b + more or (s and s[0] >= b + more):
            continue
        v, ok = nb.separate(H, off, i, k, Rr[0], tr[0], GILBERT)
        if ok:
            h = nb.slab(H, off, i, k, v, Rr, tr, r)
            seen_d[n], seen_ax[n], seen_R[n], seen_t[n] = max(h[0], fa), v, Rr[0], tr[0]
            if h[0] >= b + more or h[1] >= b:
                continue
        out.append((at, more))
    return out


def test_the_screen_hands_the_meshes_what_the_chain_did():
    rng = np.random.default_rng(1)
    P = 6
    hulls = [rng.normal(0, 10, (rng.integers(5, 40), 3)) + rng.normal(0, 30, 3) for _ in range(P)]
    H = np.ascontiguousarray(np.concatenate(hulls))
    off = np.concatenate([[0], np.cumsum([len(h) for h in hulls])]).astype(np.int64)
    pn = np.full(P, 4, np.int64)
    pc, pr = np.ascontiguousarray(np.stack([h[:4] for h in hulls])), np.full((P, 4), 3.0)
    pairs = [(i, k) for i in range(P) for k in range(P) if i != k]
    I, K = np.array([a for a, _ in pairs], np.int64), np.array([b for _, b in pairs], np.int64)
    n, w, handed = len(pairs), nbscreen.scratch(), 0
    for _ in range(300):
        R0, t0 = [_rot(rng.normal(0, 1, 3)) for _ in range(P)], rng.normal(0, 20, (P, 3))
        R, t = np.empty((NS, P, 3, 3)), np.empty((NS, P, 3))
        for s in range(NS):
            for p in range(P):
                R[s, p] = R0[p] @ (_rot(rng.normal(0, 1e-3, 3)) if s else np.eye(3))
                t[s, p] = t0[p] + (rng.normal(0, 0.05, 3) if s else 0)
        rr, pad = rng.uniform(0, 0.3, P), rng.uniform(0, 3, P)
        seen = (np.full(n, np.nan), np.full((n, 3), np.nan), np.zeros((n, 3, 3)), np.zeros((n, 3)))
        for q in np.flatnonzero(rng.random(n) < 0.5):
            v = rng.normal(size=3)
            seen[1][q] = v / np.linalg.norm(v)
        order, base = np.arange(n, dtype=np.int64), rng.choice([0.0, 1.5], n)
        far = np.where(rng.random(n) < 0.3, rng.uniform(-5, 50, n), -np.inf)
        edge = rng.random(n) < 0.2  # on the pads' own sum, b + (pi + pk): an ulp from b + pi + pk
        far[edge] = base[edge] + (pad[I] + pad[K])[edge]
        ref = [a.copy() for a in seen]
        want = _chain(order, I, K, base, far, pad, rr, R, t, H, off, pc, pr, pn, *ref)
        got, more, at = [], np.empty(n), 0
        while (at := nbscreen.screen(order, at, I, K, base, far, pad, rr, R, t, H, off, pc, pr, pn, GILBERT,
                                     *seen, more, w)) < n:
            got.append((at, more[at]))
            at += 1
        assert got == want
        assert all(np.array_equal(a, b, equal_nan=True) for a, b in zip(seen, ref))
        handed += len(got)
    assert 0 < handed < 300 * n  # both ways taken


def test_the_screen_clears_on_the_pads_sum_as_the_chain_did():
    """far on b + (pi + pk), an ulp under full's (b + pi) + pk, with tiny pads
    (the pieces' bounds above them) and overlapping hulls (no slab): the chain
    cleared it on more = the pads' sum (review of 1d7a645)."""
    rng = np.random.default_rng(3)
    hulls = [rng.normal(0, 10, (20, 3)) for _ in range(2)]
    H, off = np.ascontiguousarray(np.concatenate(hulls)), np.array([0, 20, 40], np.int64)
    pn, pc, pr = np.full(2, 4, np.int64), np.ascontiguousarray(np.stack([h[:4] for h in hulls])), np.full((2, 4), 3.0)
    I, K, order, w, tried = np.array([0], np.int64), np.array([1], np.int64), np.array([0], np.int64), nbscreen.scratch(), 0
    for _ in range(400):
        R0, t0 = [_rot(rng.normal(0, 1, 3)) for _ in range(2)], rng.normal(0, 1, (2, 3))
        R, t = np.empty((NS, 2, 3, 3)), np.empty((NS, 2, 3))
        for s in range(NS):
            for p in range(2):
                R[s, p] = R0[p] @ (_rot(rng.normal(0, 1e-3, 3)) if s else np.eye(3))
                t[s, p] = t0[p] + (rng.normal(0, 0.05, 3) if s else 0)
        pad = rng.uniform(0, 1e-4, 2)
        if not 1.5 + (pad[0] + pad[1]) < (1.5 + pad[0]) + pad[1]:
            continue
        tried += 1
        base, far, rr = np.array([1.5]), np.array([1.5 + (pad[0] + pad[1])]), np.zeros(2)
        seen = (np.full(1, np.nan), np.full((1, 3), np.nan), np.zeros((1, 3, 3)), np.zeros((1, 3)))
        want = _chain(order, I, K, base, far, pad, rr, R, t, H, off, pc, pr, pn, *[a.copy() for a in seen])
        more = np.empty(1)
        at = nbscreen.screen(order, 0, I, K, base, far, pad, rr, R, t, H, off, pc, pr, pn, GILBERT, *seen, more, w)
        assert ([(0, more[0])] if at < 1 else []) == want
    assert tried > 10


def _blob(rng, n, c):
    V = rng.normal(0, 5, (n, 3)) + c
    F = rng.integers(0, n, (2 * n, 3))
    return V, F[(F[:, 0] != F[:, 1]) & (F[:, 1] != F[:, 2]) & (F[:, 0] != F[:, 2])]


def test_the_trees_early_walk_decides_as_the_full_one():
    rng, short, witnessed = np.random.default_rng(7), 0, 0
    for _ in range(60):
        T = nbtree.pack([nbtree.build(*_blob(rng, 40, np.zeros(3))),
                         nbtree.build(*_blob(rng, 40, rng.normal(0, 6, 3) + [12, 0, 0]))])
        e, R, t = rng.uniform(0.2, 2), [], []
        for wv in nbfall.W:
            S = _rot(e / 150 * wv[3:])
            R.append(S)
            t.append(e * wv[:3])
        R, t, nk = np.ascontiguousarray(R), np.ascontiguousarray(t), len(T[1]) - T[7][1]
        for base in (0.0, 1.5, 4.0, 8.0):
            for rr in (0.0, 0.2):
                leaf = np.full(2, -1, np.int64)
                full = nbtree.least(*T[:7], T[7][1], T[7][0], R, t, base, False, rr, nk, np.empty(2, np.int64))
                early = nbtree.least(*T[:7], T[7][1], T[7][0], R, t, base, True, rr, nk, leaf)
                assert (early < base) == (full < base) and early >= full
                nd = nbtree.need(*T[:7], T[7][1], T[7][0], R, t, base, rr, nk)  # started from early's bound
                assert (nd < base) == (full < base) and nd <= early  # its pruning is not full's: either may be lower
                seen = nbtree.witness(*T[:7], T[7][1], T[7][0], R, t, base, rr, leaf[0], leaf[1])
                assert seen == (early < base)  # the leaf it stopped at witnesses it
                for la, lb in zip(rng.integers(T[7][1], len(T[1]), 20), rng.integers(0, T[7][1], 20)):
                    if nbtree.witness(*T[:7], T[7][1], T[7][0], R, t, base, rr, la, lb):  # any witness is a true one
                        assert full < base
                        witnessed += 1
                short += full < base
    assert short and witnessed  # some short, some found from another leaf
