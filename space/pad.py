"""Padding (the industrial practice): the operational error (space/error.py)
as grown clearances at the nominal pose, not certificates over its ball.
Each part's displacement anywhere in the ball is bounded (space/nbgeom.py
pads: its whole bounding sphere carried over the ball's states, second
order and past it by its leg's ratio — the bound space/drift.py's broad
phase uses); a pair is then clear over the whole ball if its nominal mesh
distance is at least base + its pad:
  world  pad[i] + pad[k]  (each part's own motion)
  pair   that, or the least whole-sphere motion of one part relative to
         the other (k in i's frame, i in k's): one leg's bodies move
         together, so their relative motion is far below the sum
  pieces that, or space/drift.py bound(): the pieces of one part near the
         other, carried relative to it (16 spheres a part)
Every pad is a lower bound's complement — d anywhere in the ball ≥ d at
the pose − pad — so a pose a padded probe passes the certificates pass
(space/probe.py, the same bounds as their first rung). The joint tables
keep their slack (space/error.py dq). One coal query a pair (boolean at
base + pad), no memory: the verdict is the pose's.
"""

from __future__ import annotations

import math

import numpy as np

from .ik import njit
from .nbfall import NS
from .nbgeom import carry, inverse, rel, spin, within

LEVELS = ("world", "pair", "pieces")


@njit()
def _rel_carry(R, t, i, k, c, r, rr):
    Rr, tr = rel(R, t, i, k)
    f, g, h = np.empty((NS, 3)), np.empty((6, 3)), np.empty((6, 3))
    return carry(Rr, tr, c[k], r[k], spin(Rr, f, g, h, rr), f, g, h, rr)


@njit()
def pair_pads(order, I, K, R, t, rrp, pad, cw, rw, level, base, pc, pr, pn, out):  # noqa: E741
    """Per pair of order, how far it can close in over the ball (mm) at level
    0 world, 1 pair, 2 pieces -> out (filled)."""
    for j in range(len(order)):
        n = order[j]
        i, k = I[n], K[n]
        p = pad[i] + pad[k]
        if level >= 1:
            rr = max(rrp[i], rrp[k])
            p = min(p, _rel_carry(R, t, i, k, cw, rw, rr), _rel_carry(R, t, k, i, cw, rw, rr))
        if level >= 2 and p > 0:
            rr = max(rrp[i], rrp[k])
            Rr, tr = rel(R, t, i, k)
            Ri, ti = inverse(Rr, tr)
            p = min(p, within(pc, pr, pn, i, k, Rr, tr, base[n], rr), within(pc, pr, pn, k, i, Ri, ti, base[n], rr))
        out[j] = p if math.isfinite(p) else math.inf


def probe(prober, state, margin: float, limits, err, level: str = "pair"):
    """The first violation at a pose state under padding, or None (space/probe.py
    probe's contract: joint tables with the error's slack, the bolted mounts,
    then the meshes at base + pad)."""
    if err is None or limits is None:
        raise ValueError("pad: padding is the operational error's (err) and needs the joint tables (limits)")
    C = prober.C
    partners = bool(limits.partners and limits.margin == margin)
    found = limits.violations(state.leg_q, partners=partners, slack=err["dq"])
    if found:
        return found[0]
    fixed = prober.bolted_hit(margin)
    if fixed:
        return fixed
    D = prober.drift.at(state, [C.placement.pose_state(r) for r in err["ball"]], err["ratio"])
    R, t = C.placed(state)
    cand = C.candidates(R, t, margin, pad=D.pad, among=prober._among((True, partners)))
    if not len(cand):
        return None
    base = np.where(C.is_self[cand], 0.0, margin)
    full = np.empty(len(cand))
    lv = LEVELS.index(level)
    pair_pads(np.ascontiguousarray(cand, np.int64), C.I, C.K, D.R, D.t, D.rr, D.pad, D.c_whole, D.r_whole, lv,
              np.ascontiguousarray(np.where(C.is_self, 0.0, margin)), D.pc, D.pr, D.pn, full)
    need = base + full
    tf = C._transforms(R, t, cand)
    for j, n in enumerate(cand):
        i, k, kind = C.pairs[n][:3]
        if not math.isfinite(need[j]) or C.within(i, k, tf, need[j]):
            typ = "collision" if C.within(i, k, tf, 0.0) else "clearance"
            return {"type": typ, "kind": kind, "a": C.names[i], "b": C.names[k], "need": float(need[j])}
    return None
