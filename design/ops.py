"""Variant operators (design/method/ops.mjs): a design (operator parameters,
design/method/spec.py PARAMS) -> its whole scene, a DesignScene. Applied in
a fixed order, each edits the rig's joint frames and the parts' meshes
consistently (design/legops.py); rest = part id -> rigid move of its mesh.
  scale     k: crank, rod, base radius and plate radius × k (the joint
            hardware — drives, U-joints, mounts — stays the same size)
  crank     crank length (pivot -> lower U-joint), stretch       re-sweeps (built: Rc, R1)
  rod       rod length (lower -> upper joint center), stretch    re-sweeps (built: R1, Rr)
  e         total crank extension along A                        limits valid
  gamma,rho base layout: crank-pivot pair half-angle (deg) and   limits valid
            radius (mm), each leg rigidly about z; frame follows (rigid)
  r, beta   plate layout (design/variant.py) and the smallest    limits valid
            plate disk covering the mounts                       (plate only)
"re-sweeps": the joints whose two bodies change their relative geometry
(the shape's `resweep`) get their swept range again; the rest of
joint_limits.json carries over. A variant the operators cannot build (a
stretch shorter than its span, e below the built) is infeasible. Base
layouts must keep the static drives of different legs apart (built: the
paired driver housings touch; at the built ρ, γ 18.75–21.00° keeps them clear).
"""

from __future__ import annotations

import re

import coal
import numpy as np

from space.jsjson import hypot, number
from space.scene import Mesh
from space.tritri import TOUCH, segments

from .legops import DesignScene, Infeasible, base, base_layout, extension, of, stretch
from .mesh import ID
from .variant import current_design, plate_for, variant

_DRIVE = re.compile(r"^legs/leg_(\d+)/drive/")


def _len(a, b) -> float:
    return hypot(*np.subtract(a, b))  # Math.hypot's bits: the spec prints it


def built_params(rig: dict) -> dict:
    """The built twin's value of every parameter."""
    d, b, g = current_design(rig), base_layout(rig), rig["legs"][0]
    return {"r": d["r"], "beta": d["beta"], "e": d["e"], "gamma": b["gamma"], "rho": b["rho"],
            "crank": _len(g["lower"], g["pivot"]), "rod": _len(g["upper"], g["lower"]), "scale": 1}


def _get(design: dict, k: str, default):
    v = design.get(k)
    return default if v is None else v


def shape_of(design: dict, built: dict):
    """Leg-shape key: the stretches a design applies, exact (None: the built legs)."""
    k = _get(design, "scale", 1)
    d = {b: k * _get(design, b, built[b]) - built[b] for b in ("crank", "rod")}
    which = [b for b in d if abs(d[b]) > 1e-6]
    for b in d:
        if b not in which:
            d[b] = 0  # a lattice value is the built one up to float noise
    return {"key": "/".join(f"{b}{number(d[b])}" for b in which), "delta": d} if which else None


def bvh(mesh: Mesh, cache: dict):
    """The mesh's coal BVH, built once (cache: id(mesh) -> (mesh, BVH), space/collide.py's)."""
    hit = cache.get(id(mesh))
    if hit and hit[0] is mesh:
        return hit[1]
    from space.collide import _bvh  # noqa: PLC0415
    m = _bvh(mesh.V, mesh.F)
    cache[id(mesh)] = (mesh, m)
    return m


def drives_overlap(s, rig: dict, cache: dict) -> bool:
    """Do the static drive parts (motor, gearbox housing) of different legs
    cross (base layouts)? The collider never tests static pairs. Contact as
    the collider counts it: facets that cut each other along a segment of at
    least TOUCH; point contact and tangency (the built pairs' driver housings,
    0.00 mm) do not count, nor do coplanar faces (space/tritri.py; three-mesh-bvh
    can count an edge lying in a coplanar face)."""
    moving = {pid for g in rig["legs"] for b in rig["bodies"] for pid in g["bodies"][b]}
    parts = []
    for p in s.catalog["parts"]:
        leg = _DRIVE.match(p["name"])
        if not leg or p["id"] in moving or p.get("collide") is False:
            continue
        mesh, (R, t) = s.meshes[p["id"]], s.rest.get(p["id"], ID)
        lo, hi = mesh.V.min(0), mesh.V.max(0)
        corners = np.array([[(hi if c >> k & 1 else lo)[k] for k in range(3)] for c in range(8)]) @ R.T + t
        parts.append((int(leg[1]), mesh, R, t, corners.min(0), corners.max(0)))
    req = coal.CollisionRequest()
    req.num_max_contacts, req.enable_contact = 1 << 20, False
    for i, A in enumerate(parts):
        for B in parts[i + 1:]:
            if A[0] == B[0] or not ((A[4] <= B[5]).all() and (B[4] <= A[5]).all()):
                continue
            res = coal.CollisionResult()
            coal.collide(bvh(A[1], cache), coal.Transform3s(A[2], A[3]), bvh(B[1], cache),
                         coal.Transform3s(B[2], B[3]), req, res)
            if not res.isCollision():
                continue
            cs = res.getContacts()
            b1, b2 = np.array([c.b1 for c in cs]), np.array([c.b2 for c in cs])
            Ta = A[1].V[A[1].F[b1]] @ A[2].T + A[3]
            Tb = B[1].V[B[1].F[b2]] @ B[2].T + B[3]
            st, en, hit = segments(Ta, Tb)
            if (hit & (np.linalg.norm(en - st, axis=1) >= TOUCH)).any():
                return True
    return False


class Ops:
    """shape(design) -> leg-shape scene (before base and plate layout, cached);
    build(design) -> DesignScene | {"infeasible": why}. cache: the BVHs of
    every mesh seen (pass it to space.collide.Collider)."""

    def __init__(self, scene):
        self.built, self.ref = built_params(scene.rig), base_layout(scene.rig)
        self.s0, self.shapes, self.cache = of(scene), {}, {}

    def shape(self, design: dict):
        sh, e = shape_of(design, self.built), _get(design, "e", self.built["e"])
        key = (sh["key"] if sh else "built", e)
        if key not in self.shapes:
            try:
                s = self.s0
                if sh:
                    s = stretch(stretch(s, "crank", sh["delta"]["crank"]), "rod", sh["delta"]["rod"])
                self.shapes[key] = extension(s, e)
            except Infeasible as x:
                self.shapes[key] = {"infeasible": str(x)}
        return self.shapes[key]

    def build(self, design: dict):
        p = {**self.built, **{k: v for k, v in design.items() if v is not None}}
        k, legs = p["scale"], self.shape(p)
        if isinstance(legs, dict):
            return legs
        s = base(legs, p["gamma"], k * p["rho"], self.ref)
        if s is not legs and drives_overlap(s, s.rig, self.cache):
            return {"infeasible": "drives of two legs intersect"}
        try:
            rig = variant(s.rig, k * p["r"], p["beta"])
        except ValueError as x:  # the legs are symmetric: a disagreement is float noise of a near-singular closure
            if "legs disagree on home" in str(x):
                return {"infeasible": "near-singular closure at home"}
            raise
        if rig is None:
            return {"infeasible": "leg cannot close at home"}
        pid, R, disk = plate_for(s, rig)
        return DesignScene({**s.meshes, pid: disk}, s.catalog, {**rig, "platform": {**rig["platform"], "radius": R}},
                           s.rest, list(s.resweep), R)


make_ops = Ops


def materialize(s) -> dict:
    """Meshes with every rest transform applied (mass properties, viewers)."""
    out = dict(s.meshes)
    for pid, (R, t) in s.rest.items():
        out[pid] = Mesh(s.meshes[pid].V @ R.T + t, s.meshes[pid].F)
    return out
