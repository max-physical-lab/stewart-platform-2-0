"""The collision heat field at a pose (was web/control/field.js and refine.js,
in the browser): every part in a collision or a near miss of the report
(space/report.py), its facets near what it meets refined to RES mm, and at
each vertex the signed distance to the nearest partner (< 0 inside it). The
page (web/control/heat.js) only colors and draws them.

Facets come from the render meshes (model.glb, CAD coordinates: the part's
own frame). Only those within FADE of a partner are kept: a facet's distance
changes by at most its longest edge across it, so its corners bound it; one
longer than COARSE is bounded from its centroid instead. Refinement (refine)
cuts the longest piece of all first under one BUDGET, so when it binds every
part is left at the same resolution; slivers are cut across their length
only, tapering ones as bands (2^k pieces, not 3^k). The sign is the
angle-weighted pseudo-normal's at the closest point (Bærentzen & Aanæs 2005;
on an edge or a corner one face's normal can point the wrong way). A point in
a partner's bearing zone (the joint the two bodies share: contact by design)
has no distance to that partner.
"""

from __future__ import annotations

import base64
import time

import coal
import numpy as np

from .refine import refine

FADE = 4.0  # mm: farther (or deeper) is not drawn
RES = 1.25  # mm: longest edge of a refined facet
COARSE = 8.0  # mm: a facet longer than this is bounded from its centroid
BUDGET = 80000  # facets in all
TOUCH = 1e-3  # mm: faces this close to the closest point meet there
FAR = 1e9  # mm: no partner within reach (JSON has no infinity)
_POINT = coal.Sphere(1e-9)


def _b64(a) -> str:
    return base64.b64encode(np.ascontiguousarray(a, np.float32).tobytes()).decode()


class Mesh:
    """A partner: its BVH, face normals and vertex → faces, in its own frame."""

    def __init__(self, V, F, bvh):
        self.V, self.F, self.bvh = V, F, bvh
        n = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
        self.area2 = np.linalg.norm(n, axis=1)
        self.N = n / np.where(self.area2 > 0, self.area2, 1)[:, None]
        order = np.argsort(F.ravel(), kind="stable")
        self.vf = (order // 3, np.searchsorted(F.ravel()[order], np.arange(len(V) + 1)))

    def faces_at(self, v: int) -> np.ndarray:
        return self.vf[0][self.vf[1][v]:self.vf[1][v + 1]]

    def normal(self, f: int, x: np.ndarray) -> np.ndarray:
        """Outward pseudo-normal at x, a point on face f."""
        a, b, c = self.V[self.F[f]]
        e = [np.linalg.norm(c - b), np.linalg.norm(a - c), np.linalg.norm(b - a)]
        if self.area2[f] > 0 and min(e) > 0:
            bary = _bary(x, a, b, c)
            if min(bary[k] * self.area2[f] / e[k] for k in range(3)) > TOUCH:
                return self.N[f]
        out = np.zeros(3)  # on an edge or a corner: the faces meeting there, a corner by its angle
        for g in {int(h) for v in self.F[f] for h in self.faces_at(v)}:
            tri = self.V[self.F[g]]
            if np.linalg.norm(_closest(x, *tri) - x) > TOUCH:
                continue
            w = np.pi
            for k in range(3):
                if np.linalg.norm(tri[k] - x) <= TOUCH:
                    p, q = tri[(k + 1) % 3] - tri[k], tri[(k + 2) % 3] - tri[k]
                    w = np.arccos(np.clip(p @ q / (np.linalg.norm(p) * np.linalg.norm(q) + 1e-300), -1, 1))
                    break
            out += w * self.N[g]
        return out


def _bary(x, a, b, c):
    v0, v1, v2 = b - a, c - a, x - a
    d00, d01, d11, d20, d21 = v0 @ v0, v0 @ v1, v1 @ v1, v2 @ v0, v2 @ v1
    den = d00 * d11 - d01 * d01
    v, w = (d11 * d20 - d01 * d21) / den, (d00 * d21 - d01 * d20) / den
    return np.array([1 - v - w, v, w])


def _closest(x, a, b, c):
    """The closest point of triangle abc to x (Ericson, Real-Time Collision Detection 5.1.5)."""
    ab, ac, ax = b - a, c - a, x - a
    d1, d2 = ab @ ax, ac @ ax
    if d1 <= 0 and d2 <= 0:
        return a
    bx = x - b
    d3, d4 = ab @ bx, ac @ bx
    if d3 >= 0 and d4 <= d3:
        return b
    vc = d1 * d4 - d3 * d2
    if vc <= 0 <= d1 and d3 <= 0:
        return a + d1 / (d1 - d3) * ab
    cx = x - c
    d5, d6 = ab @ cx, ac @ cx
    if d6 >= 0 and d5 <= d6:
        return c
    vb = d5 * d2 - d1 * d6
    if vb <= 0 <= d2 and d6 <= 0:
        return a + d2 / (d2 - d6) * ac
    va = d3 * d6 - d5 * d4
    if va <= 0 and d4 - d3 >= 0 and d5 - d6 >= 0:
        return b + (d4 - d3) / ((d4 - d3) + (d5 - d6)) * (c - b)
    s = 1 / (va + vb + vc)
    return a + ab * vb * s + ac * vc * s


class Heat:
    def __init__(self, inspector):
        self.ins, self.C = inspector, inspector.C
        self.by_name = {p["name"]: n for n, p in enumerate(self.C.parts)}
        self._mesh = {}

    def mesh(self, n: int) -> Mesh:
        if n not in self._mesh:
            p = self.C.parts[n]
            self._mesh[n] = Mesh(p["V"], p["F"], p["bvh"])
        return self._mesh[n]

    def field(self, pose) -> dict:
        t0 = time.perf_counter()
        st, rep = self.ins.check(pose)
        if st is None:
            return rep
        out = self.ins.summary(st, rep)
        R, t = self.C.placed(st)
        links = [(c["a"], c["b"], c.get("zone")) for c in out["collisions"] + out["near"]]
        partners = {}
        for a, b, zone in links:
            for x, y in ((a, b), (b, a)):
                if x in self.by_name and y in self.by_name:
                    partners.setdefault(x, []).append((self.by_name[y], zone))
        names = list(partners)
        probes = [Probe([(self.mesh(y), *_rel(R, t, self.by_name[x], y), zone) for y, zone in partners[x]],
                        R[self.by_name[x]], t[self.by_name[x]]) for x in names]
        jobs = [(self.C.parts[self.by_name[x]]["V"][self.C.parts[self.by_name[x]]["F"]], pr.keep) for x, pr in zip(names, probes)]
        facets = refine(jobs, RES, BUDGET)
        parts = []
        for x, pr, f in zip(names, probes, facets):
            if not len(f):
                continue
            pts = f.reshape(-1, 3)
            parts.append({"id": self.ins.id_of[x], "pos": _b64(pts), "d": _b64(pr.signed(pts))})
        out["heat"] = {"parts": parts, "facets": int(sum(len(f) for f in facets)), "fade": FADE,
                       "ms": round(1e3 * (time.perf_counter() - t0))}
        return out


def _rel(R, t, x: int, y: int) -> tuple:
    """Part x's frame -> part y's."""
    return R[y].T @ R[x], R[y].T @ (t[x] - t[y])


class Probe:
    """One part's partners [(Mesh, R, t: the part's frame -> the partner's, zone
    dict or None)], the part's frame -> world (Rx, tx): distances from its points."""

    def __init__(self, q, Rx, tx):
        self.q, self.Rx, self.tx = q, np.asarray(Rx, float), np.asarray(tx, float)
        self.cache = {}

    def _zones(self, pts) -> np.ndarray:
        """bits: point in partner k's zone."""
        world = pts @ self.Rx.T + self.tx
        mask = np.zeros(len(pts), np.int64)
        for k, (_, _, _, zone) in enumerate(self.q):
            if zone:
                c, w = np.asarray(zone["center"]), np.asarray(zone["dir"])
                v = world - c
                a = v @ w
                inside = (np.abs(a) <= zone["axial"]) & (np.linalg.norm(v - a[:, None] * w, axis=1) <= zone["radial"])
                mask |= inside.astype(np.int64) << k
        return mask

    def _raw(self, pts, signs: bool):
        """(n×K distances, n×K signs) to each partner."""
        raw, sgn = np.full((len(pts), len(self.q)), FAR), np.ones((len(pts), len(self.q)))
        req, res, I = coal.DistanceRequest(), coal.DistanceResult(), coal.Transform3s()
        for k, (m, Rr, tr, _) in enumerate(self.q):
            local = pts @ Rr.T + tr
            for i, p in enumerate(local):
                res.clear()
                coal.distance(m.bvh, I, _POINT, coal.Transform3s(np.eye(3), p), req, res)
                raw[i, k] = abs(res.min_distance)
                if signs:
                    x = np.asarray(res.getNearestPoint1(), float)
                    if m.normal(res.b1, x) @ (p - x) < 0 or res.min_distance < 0:
                        sgn[i, k] = -1
        return raw, sgn

    def corners(self, pts):
        """Cached raw distances and zone masks at vertices (shared between facets)."""
        keys = [p.tobytes() for p in np.round(pts, 3)]
        new = [i for i, key in enumerate(keys) if key not in self.cache]
        if new:
            raw, _ = self._raw(pts[new], False)
            zone = self._zones(pts[new])
            for j, i in enumerate(new):
                self.cache[keys[i]] = (raw[j], zone[j])
        return [self.cache[key] for key in keys]

    def keep(self, tri: np.ndarray, edge: float) -> bool:
        """Can a point of facet tri (3×3) come within FADE of a partner outside its zone?"""
        if edge > COARSE:
            m = tri.mean(0)
            r = np.linalg.norm(tri - m, axis=1).max()
            raw, _ = self._raw(m[None], False)
            zone = np.bitwise_and.reduce(self._zones(tri))
            return any(not zone >> k & 1 and raw[0, k] <= FADE + r for k in range(len(self.q)))
        (ra, za), (rb, zb), (rc, zc) = self.corners(tri)
        hi, zone = np.maximum(np.maximum(ra, rb), rc), za & zb & zc
        return any(not zone >> k & 1 and hi[k] <= FADE + edge for k in range(len(self.q)))

    def signed(self, pts) -> np.ndarray:
        """Signed distance at each point to the nearest partner whose zone does not hold it."""
        uniq, inv = np.unique(np.round(pts, 4), axis=0, return_inverse=True)
        raw, sgn = self._raw(uniq, True)
        zone = self._zones(uniq)
        d = np.full(len(uniq), FAR)
        for k in range(len(self.q)):
            ok = ~(zone >> k & 1).astype(bool) & (raw[:, k] < FAR)
            d = np.where(ok & (sgn[:, k] * raw[:, k] < d), sgn[:, k] * raw[:, k], d)
        return d[inv.ravel()]

