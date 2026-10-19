"""The collider's boolean side (web/collide/probe.js): probe(state), the first
violation or None — the motion space's mesh test: boolean queries that stop
at the first hit; under the operational error, space/drift.py's certificates.

Same pairs and rules as check(), so the verdict is check()'s; the type is a
label only: 'collision' for a contact, 'clearance' for a pair closer than
the margin. With err ({dq, ball, ratio, rigid}: space/error.py slack's) the joint ranges
shrink by dq, and a mesh pair must keep its clearance over the error ball,
cheapest certificate first: the fast ones below (a pair they clear is clear),
then its last distance less its motion since, its
slab along the last axis, the pieces' bound, the slab along the convex
hulls' own axis; then the meshes' distance with a slab along the closest
points; where that fails, the triangle trees decide (space/nbtree.py; {need}
in the stop: the distance it would take here). Every certificate is a lower
bound on the pair's distance anywhere in the ball (space/nbfall.py: to
second order, and past it by the ratio of the joints that carry the pair).

A verdict, and the stop it reports (the first failing pair in pair order),
is a function of the state and the error alone: the memory (distances, axes,
the last culprit, tried first) only skips work — every shortcut it allows
implies a fresh certificate that passes. The JS's verdicts depended on what
was asked before (a remembered axis's own closure; the culprit's stop).

fast (with err only): the bounds alone, no exact distance and no memory —
the pieces' bound, the slab along the hulls' axis, then the triangle trees
decide (space/nbtree.py least); before them all, a pair's two-joint
clearance table (space/clearance.py: every cell its joints can reach over
the ball clears its base). Its Gilbert runs longer (REFINE) than the
mesh test's own, so its slab can clear a pair the mesh test's axis cannot
(phase 2 on felix: 23 of 300 ray stops); the mesh test therefore tries the
fast certificates first, per pair, and a pose the fast test passes the mesh
test passes by construction (the one wall's inner side: host/safety.py). It
reads nothing remembered, so its verdict is the pose's by construction.
"""

from __future__ import annotations

import numpy as np

from .collide import CLEAR
from .cleartables import Tables
from .drift import GILBERT, Drift
from .nbprobe import boxed, first

REACH = 3.0  # mm: a distance query looks this far past the need, so a pair well apart stays clear that long


class Probe:
    def __init__(self, collider):
        C = self.C = collider
        if getattr(C, "_moved", False):  # its bounds (drift.py, bolted_hit) take a part's slot transform as its mesh's
            raise ValueError("Probe: a collider with rest transforms (a design variant) is not supported; use check()")
        self.drift = Drift(C)
        n = len(C.pairs)  # per pair, remembered: d (or a lower bound on it), an axis fixed in i's CAD
        self.seen_d = np.full(n, np.nan)  # frame (nan: none), k's placement in i's frame then
        self.seen_ax = np.full((n, 3), np.nan)
        self.seen_R, self.seen_t = np.zeros((n, 3, 3)), np.zeros((n, 3))
        self.culprit = -1  # the pair that hit last: tried first (a bisection keeps hitting it)
        self._bolted = {}
        self._meshed, self._base = {}, {}  # the pairs the meshes decide (per tables' use), bases per margin
        self._out = np.empty(n, np.int64)  # fast: the broad phase's pairs
        self.c_whole, self.r_whole = self.drift.c_whole, self.drift.r_whole
        self.tables = Tables.load(C)  # the two-joint clearance tables (space/clearance.py), a fast certificate

    def hit(self, n, R, t, state, tf, base):
        """Pair n's boolean narrow phase -> 'collision', 'clearance' (closer
        than base > 0) or None."""
        i, k, kind, joint, _ = self.C.pairs[n]
        if base > 0:
            if not self.C.within(i, k, tf, base):
                return None
            return "collision" if self.C.within(i, k, tf, 0.0) else "clearance"
        s, _ = self.C.contacts(i, k, joint, R, t, state, tf)
        return "collision" if len(s) else None

    def nearest(self, n, R, tf, cap):
        """Pair n's mesh distance up to cap (inf beyond) and the direction from
        i's closest point to k's in i's CAD frame (None at a contact or beyond)."""
        i, k = self.C.pairs[n][:2]
        d, pa, pb = self.C.distance(i, k, tf)
        if not d <= cap:
            return np.inf, None
        if d <= 0:  # intersecting: coal's two points are then arbitrary, not a direction
            return 0.0, None
        v = pb - pa
        m = np.linalg.norm(v)
        return d, (R[i].T @ (v / m) if m > 1e-6 else None)

    def _rel(self, R, t, i, k):
        return R[i].T @ R[k], R[i].T @ (t[k] - t[i])

    def far(self, pairs, R, t) -> np.ndarray:
        """Per pair, its remembered distance less how far part k has moved in
        i's frame since (its bounding sphere); -inf where nothing is remembered."""
        I, K = self.C.I[pairs], self.C.K[pairs]
        Rn = np.swapaxes(R[I], -1, -2) @ R[K]
        tn = np.einsum("nji,nj->ni", R[I], t[K] - t[I])
        c = self.c_whole[K]
        Rm, tm = self.seen_R[pairs], self.seen_t[pairs]
        tr = np.clip((np.einsum("nij,nij->n", Rn, Rm) - 1) / 2, -1, 1)
        d = np.linalg.norm(np.einsum("nij,nj->ni", Rn - Rm, c) + tn - tm, axis=1) + self.r_whole[K] * np.arccos(tr)
        out = self.seen_d[pairs] - d
        return np.where(np.isnan(out), -np.inf, out)

    def remember(self, n, d, axis, R, t):
        i, k = self.C.pairs[n][:2]
        self.seen_d[n] = d
        self.seen_ax[n] = np.nan if axis is None else axis
        self.seen_R[n], self.seen_t[n] = self._rel(R, t, i, k)

    def bolted_hit(self, margin):
        """Mount–mount pairs at their bolted placement, once per margin: the first violation or None."""
        if margin not in self._bolted:
            C, rig = self.C, self.C.rig
            R, t = np.tile(np.eye(3), (len(C.parts), 1, 1)), np.zeros((len(C.parts), 3))
            for n, p in enumerate(C.parts):
                if p["m"].group == "platform" and p["m"].leg >= 0:
                    M = rig["legs"][p["m"].leg]["mount"]
                    R[n], t[n] = np.array(M["R"], float).reshape(3, 3), M["t"]
            first = None
            for n in np.flatnonzero(C.mount):
                i, k, kind = C.pairs[n][:3]
                tf = C._transforms(R, t, np.array([n]))
                kind_hit = self.hit(n, R, t, None, tf, margin)
                if kind_hit:
                    first = {"type": kind_hit, "kind": kind, "a": C.names[i], "b": C.names[k]}
                    break
            self._bolted[margin] = first
        return self._bolted[margin]

    @classmethod
    def of(cls, collider) -> "Probe":
        """The collider's one probe: every space on it shares its memory and culprit (as the JS collider)."""
        if getattr(collider, "_probe", None) is None:
            collider._probe = cls(collider)
        return collider._probe

    def probe(self, state, margin: float = CLEAR, limits=None, err=None, fast: bool = False):
        """The first violation at a pose state (the mounts bolted to the plate),
        or None: a joint past its table ({kind: 'joint', …}), else {type, kind,
        a, b[, need]}. err: {dq, ball, ratio, rigid} (space/error.py slack: the IK at the
        ball's states; their placement states are built only once the tables and
        the bolted mounts pass)."""
        if err is not None and limits is None:
            raise ValueError("probe: the operational error needs the joint tables (limits): adjacent bodies "
                             "have no slack without them")
        if fast and err is None:
            raise ValueError("probe: fast is the error ball's bounds (err)")
        if not margin > 0:
            raise ValueError(f"probe margin {margin}: want > 0")
        C = self.C
        partners = bool(limits is not None and limits.partners and limits.margin == margin)
        if limits is not None:
            found = limits.violations(state.leg_q, partners=partners, slack=err["dq"] if err else None)
            if found:
                return found[0]
        fixed = self.bolted_hit(margin)
        if fixed:
            return fixed
        if err:
            Rb, tb = C.placement.batch(err["ball"])
            D = self.drift.placed(np.concatenate([state.R[None], Rb]), np.concatenate([state.t[None], tb]),
                                  err["ratio"], err["rigid"])
        else:
            D = None
        R, t = C.placed(state)
        among = self._among((limits is not None, partners))
        if fast:  # the same broad phase compiled, its pair list kept (space/nbprobe.py)
            n = boxed(np.ascontiguousarray(R), np.ascontiguousarray(t), C.corners, margin / 2 + D.pad, C.I, C.K,
                      among, self._out)
            return self._bounded(self._out[:n], margin, D, state.leg_q, err["dq"])
        cand = C.candidates(R, t, margin, pad=D.pad if D else None, among=among)
        order = cand  # pair order: the stop reported
        tf = C._transforms(R, t, cand)
        if D is not None:  # the cheapest certificate, for every pair at once: clear by its memory
            far = self.far(order, R, t)
            base = np.where(C.is_self[order], 0.0, margin)  # joint >= 0 pairs: tabled, so not among them
            keep = far < base + D.pad[C.I[order]] + D.pad[C.K[order]]
            order, far = order[keep], far[keep]
            keep = self._open(order, margin, D, state.leg_q, err["dq"])  # the fast certificates first: they decide
            order, far = order[keep], far[keep]
        else:
            far = np.full(len(order), -np.inf)
        far = dict(zip(order.tolist(), far))
        if self.culprit in far:  # the pair that hit last first (a bisection keeps hitting it) ...
            found = self._test(self.culprit, R, t, state, tf, margin, D, far[self.culprit])
            if found:  # ... but the stop reported is the first in pair order, whatever came before
                for n in order[: order.tolist().index(self.culprit)]:
                    first = self._test(n, R, t, state, tf, margin, D, far[n])
                    if first:
                        self.culprit = int(n)
                        return first
                return found
        for n in order:
            if n != self.culprit:
                found = self._test(n, R, t, state, tf, margin, D, far[n])
                if found:
                    self.culprit = int(n)
                    return found
        return None

    def _among(self, key):
        """The pairs the meshes decide (not bolted, not tabled), kept per tables' use: `key` =
        (limits given, partners tabled)."""
        if key not in self._meshed:
            C = self.C
            tabled = (C.joint >= 0) | (C.partner & key[1]) if key[0] else np.zeros(len(C.pairs), bool)
            self._meshed[key] = np.flatnonzero(~C.mount & ~tabled).astype(np.int64)
        return self._meshed[key]

    def _first(self, order, margin, D, q, dq) -> int:
        """Index into order of the first pair no fast certificate clears at its base, or -1."""
        C = self.C
        if margin not in self._base:
            self._base[margin] = np.where(C.is_self, 0.0, margin)
        return first(np.ascontiguousarray(order, np.int64), C.I, C.K, self._base[margin], D.R, D.t, D.rr, D.pad,
                     D.c_whole, D.r_whole, D.H, D.off, D.pc, D.pr, D.pn, *D.T, GILBERT, *self.tables.args,
                     np.ascontiguousarray(q, float), np.ascontiguousarray(dq, float))

    def _open(self, order, margin, D, q, dq) -> np.ndarray:
        """Which pairs of order the fast certificates leave open (a mask, order kept)."""
        keep, s = np.zeros(len(order), bool), 0
        while s < len(order):
            j = self._first(order[s:], margin, D, q, dq)
            if j < 0:
                break
            keep[s + j] = True
            s += j + 1
        return keep

    def _bounded(self, order, margin, D, q, dq):
        """The pairs by the bounds alone (fast, space/nbprobe.py): the first whose
        distance over the ball no lower bound puts at its base or more, or None."""
        C = self.C
        j = self._first(order, margin, D, q, dq)
        base = self._base[margin]
        if j < 0:
            return None
        i, k, kind = C.pairs[order[j]][:3]
        return {"type": "bound", "kind": kind, "a": C.names[i], "b": C.names[k],  # no certificate, not a contact
                "need": float(base[order[j]])}

    def _test(self, n, R, t, state, tf, margin, D, far):
        C = self.C
        i, k, kind, joint, _ = C.pairs[n]
        base = 0.0 if kind == "self" else margin
        out = lambda typ, need=None: {"type": typ, "kind": kind, "a": C.names[i], "b": C.names[k],  # noqa: E731
                                      **({"need": need} if need is not None else {})}
        if D is None or joint >= 0:
            typ = self.hit(n, R, t, state, tf, base)
            return out(typ) if typ else None
        full = base + D.pad[i] + D.pad[k]
        if far >= full:
            return None
        # The memory only skips work: each shortcut below implies the fresh
        # test d ≥ base + more (bound ≤ the pads; far and any slab gap ≤ d), so
        # a verdict is a function of the pose and the error alone, never of
        # what was asked before (the JS also passed on a remembered axis's own
        # closure, s0 − s1 ≥ base: an answer that depended on history).
        ax = self.seen_ax[n]
        s = D.slab(i, k, ax) if not np.isnan(ax[0]) else None
        if s and s[0] >= full:
            return None
        more = D.bound(i, k, base)
        if far >= base + more or (s and s[0] >= base + more):
            return None
        a = D.separate(i, k)  # the fresh certificates: Gilbert's axis, then the meshes
        h = D.slab(i, k, a) if a is not None else None
        if h:
            self.remember(n, max(h[0], far), a, R, t)
            if h[0] >= base + more or h[1] >= base:
                return None
        known = None if np.isnan(self.seen_ax[n][0]) else self.seen_ax[n].copy()
        d, axis = self.nearest(n, R, tf, base + more + REACH)
        self.remember(n, min(d, base + more + REACH), axis if axis is not None else known, R, t)
        if d >= base + more:
            return None
        typ = "clearance" if d > 0 else "collision"
        if axis is not None and D.slab(i, k, axis)[1] >= base:
            return None
        if d < base:
            return out(typ, base)  # short of the design's clearance already
        low = D.least(i, k, base, early=False)  # the triangle trees: the near features themselves
        return None if low >= base else out(typ, base + d - low)  # need: what it would take here
