"""The collider's boolean side (web/collide/probe.js): probe(state), the first
violation or None — the motion space's mesh test: boolean queries that stop
at the first hit; under the operational error, space/drift.py's certificates.

Same pairs and rules as check(), so the verdict is check()'s; the type is a
label only: 'collision' for a contact, 'clearance' for a pair closer than
the margin. With err ({dq, ball, ratio}: space/error.py slack's) the joint ranges
shrink by dq, and a mesh pair must keep its clearance over the error ball,
cheapest certificate first: its last distance less its motion since, its
slab along the last axis, the pieces' bound, the slab along the convex
hulls' own axis; then the meshes' distance with a slab along the closest
points; where that fails, the triangle trees decide (space/nbtree.py; {need}
in the stop: the distance it would take here). Every certificate is a lower
bound on the pair's distance anywhere in the ball (space/nbfall.py: to
second order, and past it by the ratio of the legs that carry the pair).

A verdict, and the stop it reports (the first failing pair in pair order),
is a function of the state and the error alone: the memory (distances, axes,
the last culprit, tried first) only skips work — every shortcut it allows
implies a fresh certificate that passes. The JS's verdicts depended on what
was asked before (a remembered axis's own closure; the culprit's stop).
"""

from __future__ import annotations

import numpy as np

from .collide import CLEAR
from . import nbscreen
from .bvh import Transforms
from .drift import GILBERT, Drift

REACH = 3.0  # mm: a distance query looks this far past the need, so a pair well apart stays clear that long


class Later:
    """A stop's need, base + d less the trees' least over every leaf pair
    (not the first short one, which decides the verdict): ~15 ms, and a
    bisection drops all its stops but the last, so it is computed when the
    stop is reported (finish)."""

    __slots__ = ("plus", "low")

    def __init__(self, plus, low):
        self.plus, self.low = plus, low

    def __call__(self) -> float:
        return self.plus - self.low()


def finish(stop):
    """A stop as reported: its need computed -> stop (in place)."""
    if stop and isinstance(stop.get("need"), Later):
        stop["need"] = stop["need"]()
    return stop


class Probe:
    """One per collider (Probe.of), shared by its spaces: its memory and its
    kernels' scratch are not for two threads at once (the host serializes
    each collider's questions behind one lock)."""

    def __init__(self, collider):
        C = self.C = collider
        if getattr(C, "_moved", False):  # its bounds (drift.py, bolted_hit) take a part's slot transform as its mesh's
            raise ValueError("Probe: a collider with rest transforms (a design variant) is not supported; use check()")
        self.drift = Drift(C)
        n = len(C.pairs)  # per pair, remembered: d (or a lower bound on it), an axis fixed in i's CAD
        self.seen_d = np.full(n, np.nan)  # frame (nan: none), k's placement in i's frame then
        self.seen_ax = np.full((n, 3), np.nan)
        self.seen_R, self.seen_t = np.zeros((n, 3, 3)), np.zeros((n, 3))
        self.seen_leaf = np.full((n, 2), -1, np.int64)  # the trees' last short leaf pair (k's node, i's)
        self.culprit = -1  # the pair that hit last: tried first (a bisection keeps hitting it)
        self._bolted, self._among = {}, {}
        self.c_whole, self.r_whole = self.drift.c_whole, self.drift.r_whole
        self._w = nbscreen.scratch()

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

    def probe(self, state, margin: float = CLEAR, limits=None, err=None, later: bool = False):
        """The first violation at a pose state (the mounts bolted to the plate),
        or None: a joint past its table ({kind: 'joint', …}), else {type, kind,
        a, b[, need]}. err: {dq, ball, ratio} (space/error.py slack: the IK at the
        ball's states; their placement states are built only once the tables and
        the bolted mounts pass). later: a stop's need is left to finish()."""
        found = self._probe(state, margin, limits, err)
        return found if later else finish(found)

    def _probe(self, state, margin, limits, err):
        if err is not None and limits is None:
            raise ValueError("probe: the operational error needs the joint tables (limits): adjacent bodies "
                             "have no slack without them")
        if not margin > 0:
            raise ValueError(f"probe margin {margin}: want > 0")
        C = self.C
        partners = bool(limits is not None and limits.partners and limits.margin == margin)
        if limits is not None:
            found = limits.first(state.leg_q, partners=partners, slack=err["dq"] if err else None)
            if found:
                return found
        fixed = self.bolted_hit(margin)
        if fixed:
            return fixed
        D = self.drift.at_ball(state, *C.placement.ball_states(err["ball"]), err["ratio"]) if err else None
        R, t = C.placed(state)
        key = (limits is not None, partners)  # the pairs the meshes decide
        if key not in self._among:
            tabled = (C.joint >= 0) | (C.partner & partners) if limits is not None else np.zeros(len(C.pairs), bool)
            self._among[key] = np.flatnonzero(~C.mount & ~tabled)
        cand = C.candidates(R, t, margin, pad=D.pad if D else None, among=self._among[key])
        tf = Transforms(R, t)
        order = cand  # pair order: the stop reported
        if D is not None:  # the cheapest certificate, for every pair at once: clear by its memory
            far = np.empty(len(order))
            nbscreen.far(order, C.I, C.K, R, t, self.c_whole, self.r_whole, self.seen_d, self.seen_R, self.seen_t, far)
            base = np.where(C.is_self[order], 0.0, margin)  # joint >= 0 pairs: tabled (err needs limits), not among
            keep = far < base + D.pad[C.I[order]] + D.pad[C.K[order]]
            return self._screened(order[keep], base[keep], far[keep], R, t, state, tf, D)
        if self.culprit in order:  # the pair that hit last first (a bisection keeps hitting it) ...
            found = self._test(self.culprit, R, t, state, tf, margin)
            if found:  # ... but the stop reported is the first in pair order, whatever came before
                for n in order[: order.tolist().index(self.culprit)]:
                    first = self._test(n, R, t, state, tf, margin)
                    if first:
                        self.culprit = int(n)
                        return first
                return found
        for n in order:
            if n != self.culprit:
                found = self._test(n, R, t, state, tf, margin)
                if found:
                    self.culprit = int(n)
                    return found
        return None

    def _screened(self, order, base, far, R, t, state, tf, D):
        """probe's pair loop under the error ball: the culprit first, then pair
        order; the cheap certificates compiled (space/nbscreen.py), the meshes here.
        The memory only skips work: each shortcut implies the fresh test
        d ≥ base + more (bound ≤ the pads; far and any slab gap ≤ d), so a
        verdict is a function of the pose and the error alone, never of what
        was asked before (the JS also passed on a remembered axis's own
        closure, s0 − s1 ≥ base: an answer that depended on history)."""
        at = np.flatnonzero(order == self.culprit)
        if len(at):
            c = at[0]
            found = self._scan(order[c:c + 1], base[c:c + 1], far[c:c + 1], R, t, state, tf, D)
            if found:
                first = self._scan(order[:c], base[:c], far[:c], R, t, state, tf, D)
                if first:
                    self.culprit = first[0]
                    return first[1]
                return found[1]
            order, base, far = np.delete(order, c), np.delete(base, c), np.delete(far, c)
        found = self._scan(order, base, far, R, t, state, tf, D)
        if found:
            self.culprit = found[0]
            return found[1]
        return None

    def _scan(self, order, base, far, R, t, state, tf, D):
        """The first of these pairs that fails -> (pair, stop), or None."""
        order = np.ascontiguousarray(order, np.int64)
        more, at, C = np.empty(len(order)), 0, self.C
        while True:
            at = nbscreen.screen(order, at, C.I, C.K, base, far, D.pad, D.rr, D.R, D.t, D.H, D.off, D.pc, D.pr,
                                 D.pn, GILBERT, self.seen_d, self.seen_ax, self.seen_R, self.seen_t, more, self._w)
            if at == len(order):
                return None
            n = int(order[at])
            found = self._mesh(n, R, t, state, tf, D, float(base[at]), float(more[at]))
            if found:
                return n, found
            at += 1

    def _test(self, n, R, t, state, tf, margin):
        """Pair n's boolean test at the design geometry (no error ball) -> its stop or None."""
        C = self.C
        i, k, kind = C.pairs[n][:3]
        typ = self.hit(n, R, t, state, tf, 0.0 if kind == "self" else margin)
        return {"type": typ, "kind": kind, "a": C.names[i], "b": C.names[k]} if typ else None

    def _mesh(self, n, R, t, state, tf, D, base, more):
        """Past the cheap certificates (more: the pieces' bound): the meshes'
        distance, the slab along its closest points, the triangle trees."""
        C = self.C
        i, k, kind = C.pairs[n][:3]
        out = lambda typ, need=None: {"type": typ, "kind": kind, "a": C.names[i], "b": C.names[k],  # noqa: E731
                                      **({"need": need} if need is not None else {})}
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
        leaf = self.seen_leaf[n]  # the leaf pair the trees stopped at last: a witness, checked first
        if not D.witness(i, k, base, leaf) and D.least(i, k, base, leaf=leaf) >= base:
            return None  # the triangle trees, the near features themselves: no leaf pair short
        return out(typ, Later(base + d, D.least_later(i, k, base)))  # need: what it would take here
