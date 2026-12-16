"""The collider's boolean side: probe(state), the first
violation or None — the motion space's mesh test: boolean queries that stop
at the first hit; under the operational error, space/drift.py's certificates.

Same pairs and rules as check(), so the verdict is check()'s; the type is a
label only: 'collision' for a contact, 'clearance' for a pair closer than
the margin. With err ({dq, ball, ratio, rigid}: space/error.py slack's) the joint ranges
shrink by dq, and a mesh pair must keep its clearance over the error ball,
cheapest certificate first: its last distance less its motion since, its
slab along the last axis, the pieces' bound, the slab along the convex hulls'
own axis (space/nbscreen.py); then the fast wall's (below); then the meshes'
distance with a slab along the closest points; where that fails, the
triangle trees decide (space/nbtree.py; {need} in the stop: the distance it
would take here). Every certificate is a lower bound on the pair's distance
anywhere in the ball (space/nbfall.py: to second order, and past it by the
ratio of the joints that carry the pair).

A verdict, and the stop it reports (the first failing pair in pair order),
is a function of the state and the error alone: the memory (distances, axes,
the last culprit, tried first) only skips work — every shortcut it allows
implies a fresh certificate that passes.

fast (with err only): the bounds alone, no exact distance and no memory —
the pieces' bound, the slab along the hulls' axis, then the trees (nbtree
least; space/nbprobe.py); before them all, a pair's two-joint clearance
table (space/clearance.py: every cell its joints can reach over the ball
clears its base). Its Gilbert runs longer (REFINE) than the screen's, so it
can clear a pair the screen cannot (phase 2 on felix: 23 of 300 ray stops);
the mesh test tries it on every pair the screen leaves, from the same broad
phase (nbbroad.boxed), so a pose the fast test passes the mesh test passes
by construction (the one wall's inner side: host/safety/guard.py). It reads
nothing remembered, so its verdict is the pose's by construction.
"""

from __future__ import annotations

import copy

import numpy as np

from . import collide, nbscreen, terms
from .collide import CLEAR, Collider
from .cleartables import Tables
from .drift import GILBERT, Drift
from .nbbroad import Grouped, boxed
from .nbprobe import first
from .need import Later, finish

REACH = 3.0  # mm: a distance query looks this far past the need, so a pair well apart stays clear that long


class Probe:
    """One per collider (Probe.of), shared by its spaces: its memory and its
    kernels' scratch are not for two threads at once (the host serializes
    each collider's questions behind one lock)."""

    def __init__(self, collider: Collider):
        C = self.C = collider
        if C._moved:  # its bounds (drift.py, bolted_hit) take a part's slot transform as its mesh's
            raise ValueError("Probe: a collider with rest transforms (a design variant) is not supported; use check()")
        self.drift = Drift(C)
        n = len(C.pairs)  # per pair, remembered: d (or a lower bound on it), an axis fixed in i's CAD
        self.seen_d = np.full(n, np.nan)  # frame (nan: none), k's placement in i's frame then
        self.seen_ax = np.full((n, 3), np.nan)
        self.seen_R, self.seen_t = np.zeros((n, 3, 3)), np.zeros((n, 3))
        self.seen_leaf = np.full((n, 2), -1, np.int64)  # the trees' last short leaf pair (k's node, i's)
        self.culprit = -1  # the pair that hit last: tried first (a bisection keeps hitting it)
        self._bolted = {}
        self._meshed, self._groups = {}, {}  # the pairs the meshes decide (per tables' use), by slot pair
        self._out = np.empty(n, np.int64)  # the error ball's broad phase (both tests)
        self.c_whole, self.r_whole = self.drift.c_whole, self.drift.r_whole
        self.scratch = nbscreen.scratch()
        self.tables = Tables.load(C)  # the two-joint clearance tables (space/clearance.py), a fast certificate

    def lane(self) -> Probe:
        """A probe for a thread of its own on the same collider: its memory (the distances and axes it has seen, the last culprit), the
        broad phase's output and every kernel's scratch are new; the certificates, tables, hulls and trees are the collider's, shared read-only.
        The memory only skips work (a verdict is a function of the pose and the error alone), so a lane answers as any other."""
        p = copy.copy(self)
        n = len(self.C.pairs)
        p.drift = self.drift.lane()
        p.tables = self.tables.lane()
        p.seen_d, p.seen_ax = np.full(n, np.nan), np.full((n, 3), np.nan)
        p.seen_R, p.seen_t = np.zeros((n, 3, 3)), np.zeros((n, 3))
        p.seen_leaf = np.full((n, 2), -1, np.int64)
        p.culprit = -1
        p._out = np.empty(n, np.int64)
        p.scratch = nbscreen.scratch()
        return p

    def hit(self, n, R, t, state, base):
        """Pair n's boolean narrow phase -> 'collision', 'clearance' (closer
        than base > 0) or None."""
        i, k, kind, joint, _ = self.C.pairs[n]
        if base > 0:
            if not self.C.within(i, k, R, t, base):
                return None
            return "collision" if self.C.within(i, k, R, t, 0.0) else "clearance"
        s, _ = self.C.contacts(i, k, joint, R, t, state)
        return "collision" if len(s) else None

    def nearest(self, n, R, t, cap):
        """Pair n's mesh distance up to cap (inf beyond) and the direction from
        i's closest point to k's in i's CAD frame (None at a contact or beyond)."""
        i, k = self.C.pairs[n][:2]
        d, pa, pb = self.C.distance(i, k, R, t, cap)
        if not d <= cap:
            return np.inf, None
        if d <= 0:  # intersecting: coal's two points are then arbitrary, not a direction
            return 0.0, None
        v = pb - pa
        m = np.linalg.norm(v)
        return d, (R[i].T @ (v / m) if m > 1e-6 else None)

    def remember(self, n, d, axis, R, t):
        i, k = self.C.pairs[n][:2]
        self.seen_d[n] = d
        self.seen_ax[n] = np.nan if axis is None else axis
        self.seen_R[n], self.seen_t[n] = R[i].T @ R[k], R[i].T @ (t[k] - t[i])  # k's placement in i's frame

    def bolted_hit(self, margin):
        """Mount–mount pairs at their bolted placement, once per margin (between the true surfaces): the first
        violation or None."""
        key, bases = (margin, terms.SLACK), self.C.bases(margin)
        if key not in self._bolted:
            C, rig = self.C, self.C.rig
            R, t = np.tile(np.eye(3), (len(C.parts), 1, 1)), np.zeros((len(C.parts), 3))
            for n, p in enumerate(C.parts):
                if p["m"].group == "platform" and p["m"].leg >= 0:
                    M = rig["legs"][p["m"].leg]["mount"]
                    R[n], t[n] = np.array(M["R"], float).reshape(3, 3), M["t"]
            first = None
            for n in np.flatnonzero(C.mount):
                i, k, kind = C.pairs[n][:3]
                kind_hit = self.hit(n, R, t, None, float(bases[n]))
                if kind_hit:
                    first = {"type": kind_hit, "kind": kind, "a": C.names[i], "b": C.names[k]}
                    break
            self._bolted[key] = first
        return self._bolted[key]

    @classmethod
    def of(cls, collider) -> "Probe":
        """The collider's one probe: every space on it shares its memory and culprit."""
        if collider._probe is None:
            collider._probe = cls(collider)
        return collider._probe

    def probe(self, state, margin: float = CLEAR, limits=None, err=None, later: bool = False, fast: bool = False):
        """The first violation at a pose state (the mounts bolted to the plate),
        or None: a joint past its table ({kind: 'joint', …}), else {type, kind,
        a, b[, need]}. err: {dq, ball, ratio, rigid} (space/error.py slack: the IK at the
        ball's states; their placement states are built only once the tables and
        the bolted mounts pass). later: a stop's need is left to finish()."""
        found = self._probe(state, margin, limits, err, fast)
        return found if later else finish(found)

    def _probe(self, state, margin, limits, err, fast):
        if err is not None and limits is None:
            raise ValueError(
                "probe: the operational error needs the joint tables (limits): adjacent bodies have no slack without them"
            )
        if fast and err is None:
            raise ValueError("probe: fast is the error ball's bounds (err)")
        if not margin > 0:
            raise ValueError(f"probe margin {margin}: want > 0")
        C = self.C
        partners = bool(limits is not None and limits.partners and limits.margin == margin)
        B, on = C.bases(margin), collide.on_meshes(margin)  # each pair's base; the most, for the broad phase
        if limits is not None:
            found = limits.first(state.leg_q, partners=partners, slack=err["dq"] if err else None)
            if found:
                return found
        fixed = self.bolted_hit(margin)
        if fixed:
            return fixed
        D = (
            self.drift.at_ball(state, *C.placement.ball_states(err["ball"]), err["ratio"], err["rigid"])
            if err
            else None
        )
        R, t = C.placed(state)
        among = self._among(key := (limits is not None, partners))
        if (
            D is not None
        ):  # one broad phase for both tests (space/nbbroad.py), so the mesh test's pairs are the fast one's
            if not np.isfinite(D.pad).all():  # boxes grown by NaN overlap nothing: they would pass every pair
                raise RuntimeError("probe: the error ball's pads are not finite (a NaN pose or ratio)")  # not a refusal
            n = boxed(
                np.ascontiguousarray(R),
                np.ascontiguousarray(t),
                C.corners,
                on / 2 + D.pad,
                C.I,
                C.K,
                self._out,
                *self._groups[key].args,
            )
            cand = self._out[:n].copy()
            if fast:
                return self._bounded(cand, B, D, state.leg_q, err["dq"])
        else:
            cand = C.candidates(R, t, on, among=among)
        order = cand  # pair order: the stop reported
        if D is not None:  # the cheapest certificate, for every pair at once: clear by its memory
            far = np.empty(len(order))
            nbscreen.far(order, C.I, C.K, R, t, self.c_whole, self.r_whole, self.seen_d, self.seen_R, self.seen_t, far)
            base = B[order]  # joint >= 0 pairs: tabled (err needs limits), not among
            keep = far < base + D.pad[C.I[order]] + D.pad[C.K[order]]
            return self._screened(order[keep], base[keep], far[keep], R, t, state, D, B, err["dq"])
        if self.culprit in order:  # the pair that hit last first (a bisection keeps hitting it) ...
            found = self._test(self.culprit, R, t, state, B)
            if found:  # ... but the stop reported is the first in pair order, whatever came before
                for n in order[: order.tolist().index(self.culprit)]:
                    first = self._test(n, R, t, state, B)
                    if first:
                        self.culprit = int(n)
                        return first
                return found
        for n in order:
            if n != self.culprit:
                found = self._test(n, R, t, state, B)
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
            self._groups[key] = Grouped(C.slot, C.I, C.K, self._meshed[key])  # by slot pair: boxed's first pass
        return self._meshed[key]

    def _first(self, order, B, D: Drift, q, dq) -> int:
        """Index into order of the first pair no fast certificate clears at its base, or -1."""
        C = self.C
        return first(
            np.ascontiguousarray(order, np.int64),
            C.I,
            C.K,
            B,
            D.R,
            D.t,
            D.rr,
            D.pad,
            D.c_whole,
            D.r_whole,
            D.cH,
            D.coff,
            D.pc,
            D.pr,
            D.pn,
            *D.cT,
            D.cnodes,
            D.eps,
            GILBERT,
            *self.tables.args,
            np.ascontiguousarray(q, float),
            np.ascontiguousarray(dq, float),
            D.cgraph.args,
        )

    def _bounded(self, order, B, D, q, dq):
        """The pairs by the bounds alone (fast, space/nbprobe.py): the first whose
        distance over the ball no lower bound puts at its base or more, or None."""
        C = self.C
        j = self._first(order, B, D, q, dq)
        if j < 0:
            return None
        i, k, kind = C.pairs[order[j]][:3]
        return {
            "type": "bound",
            "kind": kind,
            "a": C.names[i],
            "b": C.names[k],  # no certificate, not a contact
            "need": float(B[order[j]]),
        }

    def _screened(self, order, base, far, R, t, state, D, B, dq):
        """probe's pair loop under the error ball: the culprit first, then pair
        order; the cheap certificates compiled (space/nbscreen.py), then the fast
        wall's (nbprobe.first) on what they leave, the meshes here.
        The memory only skips work: each shortcut implies the fresh test
        d ≥ base + more (bound ≤ the pads; far and any slab gap ≤ d), so a
        verdict is a function of the pose and the error alone, never of what
        was asked before (passing on a remembered axis's own closure,
        s0 − s1 ≥ base, would be an answer that depends on history)."""
        at = np.flatnonzero(order == self.culprit)
        if len(at):
            c = at[0]
            found = self._scan(order[c : c + 1], base[c : c + 1], far[c : c + 1], R, t, state, D, B, dq)
            if found:
                earlier = self._scan(order[:c], base[:c], far[:c], R, t, state, D, B, dq)
                if earlier:
                    self.culprit = earlier[0]
                    return earlier[1]
                return found[1]
            order, base, far = np.delete(order, c), np.delete(base, c), np.delete(far, c)
        found = self._scan(order, base, far, R, t, state, D, B, dq)
        if found:
            self.culprit = found[0]
            return found[1]
        return None

    def _scan(self, order, base, far, R, t, state, D, B, dq):
        """The first of these pairs that fails -> (pair, stop), or None."""
        order = np.ascontiguousarray(order, np.int64)
        more, at, C = np.empty(len(order)), 0, self.C
        while True:
            at = nbscreen.screen(
                order,
                at,
                C.I,
                C.K,
                base,
                far,
                D.pad,
                D.rr,
                D.R,
                D.t,
                D.H,
                D.off,
                D.pc,
                D.pr,
                D.pn,
                GILBERT,
                self.seen_d,
                self.seen_ax,
                self.seen_R,
                self.seen_t,
                more,
                self.scratch,
            )
            if at == len(order):
                return None
            n = int(order[at])
            # the fast wall's certificates before coal: they clear ~95 % of what the screen leaves (0.35 ms a
            # pair against coal's 0.7, and coal's near-parallel faces 12–100 ms); what they clear is clear
            fresh = self._first(order[at : at + 1], B, D, state.leg_q, dq) == 0
            found = self._mesh(n, R, t, state, D, float(base[at]), float(more[at])) if fresh else None
            if found:
                return n, found
            at += 1

    def _test(self, n, R, t, state, B):
        """Pair n's boolean test at the design geometry (no error ball) -> its stop or None."""
        C = self.C
        i, k, kind = C.pairs[n][:3]
        typ = self.hit(n, R, t, state, float(B[n]))  # self pairs: 0, their contacts
        return {"type": typ, "kind": kind, "a": C.names[i], "b": C.names[k]} if typ else None

    def _mesh(self, n, R, t, state, D, base, more):
        """Past the cheap certificates (more: the pieces' bound): the meshes'
        distance, the slab along its closest points, the triangle trees."""
        C = self.C
        i, k, kind = C.pairs[n][:3]
        out = lambda typ, need=None: {
            "type": typ,
            "kind": kind,
            "a": C.names[i],
            "b": C.names[k],
            **({"need": need} if need is not None else {}),
        }
        known = None if np.isnan(self.seen_ax[n][0]) else self.seen_ax[n].copy()
        d, axis = self.nearest(n, R, t, base + more + REACH)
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
