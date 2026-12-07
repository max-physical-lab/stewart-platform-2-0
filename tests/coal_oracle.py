"""coal's answers to the collider's mesh questions, as space/collide.py asked them before 2026-12-07 (OBBRSS BVHs of every part, one request and
result a thread): the oracle the compiled queries (space/nbmesh.py) are proved against (tests/test_nbmesh.py, tools/colliderproof.py).
`CoalMeshes(C).install()` makes a collider answer from coal: its within / distance / contacts, and what is built on them (pair, check, probe),
are then the old runtime's. coal is no runtime dependency: only this oracle and the clearance tables' build (space/clearance.py) load it."""

from __future__ import annotations

import coal
import numpy as np

from space.tritri import segments

ALL = 1 << 20  # contacts asked of coal: every intersecting triangle pair


def bvh(V, F):
    m = coal.BVHModelOBBRSS()
    m.beginModel(len(F), len(V))
    m.addVertices(V)
    m.addTriangles(F)
    m.endModel()
    return m


class CoalMeshes:
    def __init__(self, C):
        self.C = C
        self.bvh = [bvh(p["V"], p["F"]) for p in C.parts]

    @staticmethod
    def _tf(R, t, n):
        return coal.Transform3s(R[n], t[n])

    def within(self, i, k, R, t, margin) -> bool:
        req, res = coal.CollisionRequest(), coal.CollisionResult()
        req.num_max_contacts, req.enable_contact, req.security_margin = 1, False, margin
        coal.collide(self.bvh[i], self._tf(R, t, i), self.bvh[k], self._tf(R, t, k), req, res)
        return res.isCollision()

    def distance(self, i, k, R, t, cap=np.inf):
        req, res = coal.DistanceRequest(), coal.DistanceResult()
        coal.distance(self.bvh[i], self._tf(R, t, i), self.bvh[k], self._tf(R, t, k), req, res)
        d = res.min_distance
        return (d if d <= cap else np.inf), np.array(res.getNearestPoint1()), np.array(res.getNearestPoint2())

    def contacts(self, i, k, joint, R, t, state):
        C = self.C
        req, res = coal.CollisionRequest(), coal.CollisionResult()
        req.num_max_contacts, req.enable_contact = ALL, False
        coal.collide(self.bvh[i], self._tf(R, t, i), self.bvh[k], self._tf(R, t, k), req, res)
        z = np.zeros((0, 3))
        if not res.isCollision():
            return z, z
        cs = res.getContacts()
        b1, b2 = np.array([c.b1 for c in cs]), np.array([c.b2 for c in cs])
        A, B = C.parts[i], C.parts[k]
        Ta = A["V"][A["F"][b1]] @ R[i].T + t[i]
        Tb = B["V"][B["F"][b2]] @ R[k].T + t[k]
        s, e, hit = segments(Ta, Tb)
        s, e = s[hit], e[hit]
        if joint >= 0 and len(s):
            leg = A["m"].leg
            keep = ~(C.in_zone(s, leg, joint, state) & C.in_zone(e, leg, joint, state))
            s, e = s[keep], e[keep]
        return s, e

    def point_distance(self, y, R, t, points):
        """Each world point's unsigned distance to part y's mesh (space/depth.py's old per-point call)."""
        out = np.empty(len(points))
        sphere = coal.Sphere(1e-9)
        for n, p in enumerate(points):
            req, res = coal.DistanceRequest(), coal.DistanceResult()
            coal.distance(sphere, coal.Transform3s(np.eye(3), p), self.bvh[y], self._tf(R, t, y), req, res)
            out[n] = abs(res.min_distance)
        return out

    def install(self):
        """C answers from coal from here on (its instance's methods shadow the compiled ones); -> C."""
        for name in ("within", "distance", "contacts"):
            setattr(self.C, name, getattr(self, name))
        return self.C

    @staticmethod
    def uninstall(C):
        for name in ("within", "distance", "contacts"):
            C.__dict__.pop(name, None)
