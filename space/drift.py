"""The operational error on the meshes (web/collide/drift.js; space/error.py
has the pose side): how close two parts can come over the error ball around
a pose, cheapest certificate first. Each is a lower bound on the pair's
distance anywhere in the ball: every point of a part bounded by its own
fall over the ball's states (space/nbfall.py), past second order by the
ratio of the joints that carry the two parts (space/error.py ratios: a
part's body's, the plate's and the mounts' the ball's own turn).
  pad[i]: part i's whole bounding sphere carried in the world (the broad
    phase: a pair farther apart than base + pad[i] + pad[k] is clear);
  bound(i, k, base): how far the pair can close in — the pieces of one part
    (≤ 2^DEPTH spheres over its triangles) near the other, carried by their
    placement relative to it: a bound on any motion, sliding included, but
    blind to direction;
  slab(i, k, axis): the pair's gap along a direction fixed in part i — the
    support of k's convex hull less i's, a lower bound on their distance at
    any placement — here and its lower bound over the ball, hull vertex by
    hull vertex (so it holds where the lowest vertex changes);
  separate(i, k): an axis for the slab from the hulls alone (Gilbert);
  least(i, k, base): the two parts' triangle trees walked together, spheres
    and node slabs (space/nbtree.py) — the last resort and the tightest: it
    sees the near features themselves, not the hulls.
The probe runs pad, the memory's slab, bound and separate compiled in one
kernel per pair (space/nbscreen.py); the methods here are that chain one
call at a time (tests, tests/test_space_screen.py's reference).
Spheres and hulls are in CAD coordinates; transforms are (R, t).
"""

from __future__ import annotations

import numpy as np
from scipy.spatial import ConvexHull, QhullError

from source.jitcache import fresh

from . import nbgeom as nb
from . import nbtree
from .ik import njit
from .nbfall import NS

fresh(__file__)  # cached kernels keyed to every source they inline (source/jitcache.py)

DEPTH = 4  # pieces: triangles split at their centroids' median, 4 levels down
GILBERT = 40  # steps of the hulls' closest-direction search


def _sphere(P):
    c = (P.min(0) + P.max(0)) / 2
    return c, float(np.linalg.norm(P - c, axis=1).max())


def pieces(V, F) -> tuple:
    """Spheres covering a mesh: its triangles split at the median of their
    centroids along the longest axis, DEPTH levels -> (centers n×3, radii n)."""
    tri = V[F]
    groups, out = [np.arange(len(F))], []
    for _ in range(DEPTH):
        nxt = []
        for g in groups:
            if len(g) < 2:
                nxt.append(g)
                continue
            c = tri[g].mean(1)
            ax = np.argmax(c.max(0) - c.min(0))
            order = g[np.argsort(c[:, ax], kind="stable")]
            nxt += [order[: len(g) // 2], order[len(g) // 2:]]
        groups = nxt
    for g in groups:
        out.append(_sphere(tri[g].reshape(-1, 3)))
    return np.array([c for c, _ in out]), np.array([r for _, r in out])


def hull_points(V) -> np.ndarray:
    """A part's convex hull vertices (all vertices where qhull fails or the
    hull does not reproduce their support)."""
    try:
        H = V[ConvexHull(V).vertices]
    except QhullError:
        return V  # degenerate (flat) parts
    dirs = np.array([[1, 0, 0], [0, 1, 0], [0, 0, 1], [-1, 0, 0], [0, -1, 0], [0, 0, -1], [0.6, -0.48, 0.64]])
    ok = np.abs((H @ dirs.T).max(0) - (V @ dirs.T).max(0)).max() < 1e-6
    return H if ok else V


@njit()
def _gather(R0, t0, R, t, slot, outR, outt):
    """Each part's placement at the pose's state (R0 slots×3×3, t0) and the
    ball's (R B×slots×3×3, t) -> outR (B+1)×parts×3×3, outt (filled): a copy."""
    for n in range(R.shape[0] + 1):
        for p in range(len(slot)):
            s = slot[p]
            for a in range(3):
                outt[n, p, a] = t0[s, a] if n == 0 else t[n - 1, s, a]
                for b in range(3):
                    outR[n, p, a, b] = R0[s, a, b] if n == 0 else R[n - 1, s, a, b]


class Drift:
    def __init__(self, collider):
        self.C, self.parts = collider, collider.parts
        whole = [_sphere(p["V"]) for p in self.parts]
        self.c_whole = np.array([c for c, _ in whole])
        self.r_whole = np.array([r for _, r in whole])
        subs = [pieces(p["V"], p["F"]) for p in self.parts]
        n = max(len(r) for _, r in subs)
        self.pc, self.pr = np.zeros((len(subs), n, 3)), np.zeros((len(subs), n))
        self.pn = np.array([len(r) for _, r in subs])
        for j, (c, r) in enumerate(subs):
            self.pc[j, :len(r)], self.pr[j, :len(r)] = c, r
        hulls = [hull_points(p["V"]) for p in self.parts]
        self.H = np.ascontiguousarray(np.concatenate(hulls))
        self.off = np.concatenate([[0], np.cumsum([len(h) for h in hulls])])
        self.T = nbtree.pack([nbtree.build(p["V"], p["F"]) for p in self.parts])
        self.nodes = np.diff(np.append(self.T[7], len(self.T[1])))  # each part's tree's node count
        # the probe's first pass (space/nbprobe.py first) on each part's certificate, eps from its mesh: the hulls
        # and trees of fewer triangles, any bound they give less eps[i] + eps[k] still one on the meshes
        chulls = [hull_points(p["cert"][0]) for p in self.parts]
        self.cH = np.ascontiguousarray(np.concatenate(chulls))
        self.coff = np.concatenate([[0], np.cumsum([len(h) for h in chulls])])
        self.cT = nbtree.pack([nbtree.build(p["cert"][0], p["cert"][1]) for p in self.parts])
        self.cnodes = np.diff(np.append(self.cT[7], len(self.cT[1])))
        self.eps = np.array([p["cert"][2] for p in self.parts], float)
        if (collider.slot >= 38).any():  # a drive group turns gain × A: its ratio would want gain × the crank's turn
            raise ValueError("Drift: drive groups (gearbox internals, collide: false) have no ratio")
        self.body = np.array([(-1, 0) if s < 2 else ((s - 2) // 6, (s - 2) % 6)
                              for s in collider.slot])  # (leg, body crank … mount), or (−1, ·): the frame, the plate
        self.group = np.unique(collider.slot, return_inverse=True)[1].ravel()  # a slot's parts: one placement, one ratio

    def at(self, st, ball_states, ratio, rigid):
        """The ball around state st (ball_states: the placements at its other
        states, space/nbfall.py; ratio: each body's 6×6, rigid: the plate's,
        space/error.py slack) -> self, ready for pad/bound/slab/separate/least."""
        R, t = np.stack([s.R for s in ball_states]), np.stack([s.t for s in ball_states])
        return self.at_ball(st, R, t, ratio, rigid)

    def at_ball(self, st, R, t, ratio, rigid):
        """at, the ball's other states as slot arrays (R B×slots×3×3, t B×slots×3:
        space/platform.py Placement.ball_states)."""
        if len(R) + 1 != NS:  # the kernels' scratch (nbscreen, nbgeom) holds NS states
            raise ValueError(f"Drift: {len(R) + 1} states, want the pose and its ball's {NS - 1}")
        n = len(st.R)  # _gather reads unchecked: the slot arrays must agree
        if R.shape[1:] != (n, 3, 3) or t.shape != (len(R), n, 3) or st.t.shape != (n, 3) or self.C.slot.max() >= n:
            raise ValueError(f"Drift: ball states {R.shape}, {t.shape} for {n} slots")
        slot = self.C.slot  # scalar copies: numpy's gather and concatenate, and numba's 3×3 slice copies, ~4x slower
        self.R, self.t = np.empty((NS, len(slot), 3, 3)), np.empty((NS, len(slot), 3))
        _gather(np.ascontiguousarray(st.R, float), np.ascontiguousarray(st.t, float), np.ascontiguousarray(R, float),
                np.ascontiguousarray(t, float), np.asarray(slot, np.int64), self.R, self.t)
        leg, k = self.body[:, 0], self.body[:, 1]
        self.rr = np.where(leg >= 0, np.asarray(ratio, float)[np.maximum(leg, 0), k], float(rigid))
        self._rels = {}
        self.pad = nb.pads(self.R, self.t, self.c_whole, self.r_whole, self.rr, self.group)
        return self

    def _rr(self, i, k) -> float:
        return float(max(self.rr[i], self.rr[k]))

    def rel(self, i, k):
        """k's placement in i's frame, per state (R NS×3×3, t NS×3)."""
        key = (i, k)
        if key not in self._rels:
            self._rels[key] = nb.rel(self.R, self.t, i, k)
        return self._rels[key]

    def bound(self, i, k, base: float = 0.0) -> float:
        """How far parts i and k can close in over the ball (mm): k held in i's
        frame, i in k's, or both carried in the world, whichever is least."""
        R, t = self.rel(i, k)
        Ri, ti, rr = *nb.inverse(R, t), self._rr(i, k)
        return min(self.pad[i] + self.pad[k], nb.within(self.pc, self.pr, self.pn, i, k, R, t, base, rr),
                   nb.within(self.pc, self.pr, self.pn, k, i, Ri, ti, base, rr))

    def slab(self, i, k, axis) -> tuple:
        """Gap of i and k along `axis` (unit, fixed in i's CAD frame, i toward k)
        -> (gap here, its lower bound over the ball); gap ≤ distance."""
        R, t = self.rel(i, k)
        return nb.slab(self.H, self.off, i, k, np.asarray(axis, float), R, t, self._rr(i, k))

    def separate(self, i, k):
        """The direction from i's convex hull to k's here (Gilbert), or None where they overlap."""
        R, t = self.rel(i, k)
        v, ok = nb.separate(self.H, self.off, i, k, R[0], t[0], GILBERT)
        return v if ok else None

    def least(self, i, k, base: float, early: bool = True, leaf=None) -> float:
        """A lower bound on the pair's distance over the ball from their
        triangle trees, inf where every node pair clears base (early: the
        first leaf pair short of base gives its bound, its nodes into leaf)."""
        R, t = self.rel(i, k)
        leaf = np.empty(2, np.int64) if leaf is None else leaf
        return nbtree.least(*self.T[:7], self.T[7][k], self.T[7][i], R, t, float(base), early, self._rr(i, k),
                            int(self.nodes[k]), leaf)

    def witness(self, i, k, base: float, leaf) -> bool:
        """Whether leaf (k's node, i's: a pair least once stopped at) shows the
        trees short of base here (nbtree.witness): least(early) < base then."""
        R, t = self.rel(i, k)
        return nbtree.witness(*self.T[:7], self.T[7][k], self.T[7][i], R, t, float(base), self._rr(i, k),
                              int(leaf[0]), int(leaf[1]))

    def least_later(self, i, k, base: float):
        """The trees' bound over all their leaf pairs (nbtree.need) for this ball, computed when called
        (the placements kept): only a stop that is reported needs it. On the certificates' trees (a
        collision mesh lies within eps of its certificate: their bound less both eps bounds the meshes',
        ~25× cheaper than the collision trees at 0.01 mm), the collision trees where those find none."""
        R, t = (a.copy() for a in self.rel(i, k))
        rr, e = self._rr(i, k), float(self.eps[i] + self.eps[k])

        def low():
            c = nbtree.need(*self.cT[:7], self.cT[7][k], self.cT[7][i], R, t, float(base) + e, rr, int(self.cnodes[k]))  # pyright: ignore[reportCallIssue]  # a 7-slice star-unpacked: pyright cannot count it
            if np.isfinite(c):
                return c - e
            return nbtree.need(*self.T[:7], self.T[7][k], self.T[7][i], R, t, float(base), rr, int(self.nodes[k]))  # pyright: ignore[reportCallIssue]  # same: a star-unpacked slice
        return low
