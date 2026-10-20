"""Part-level collision at any platform state (web/collide/engine.js) on coal:
exact triangle meshes in oriented-box BVHs (OBBRSS), so a part tilted in
the CAD frame prunes as well as an aligned one (three-mesh-bvh's
axis-aligned boxes needed per-part frames and split facets for that).

Every pair of parts that can move relative to each other (space/pairs.py)
is tested on its meshes: triangle–triangle intersections give contact
segments (space/tritri.py), the exact distance gives clearance. Between two
ADJACENT bodies of a leg, contact inside the bearing zone of their joint (a
short cylinder around its axis, ZONE) is the designed interface; contact
anywhere else, and any contact between non-adjacent bodies, is a collision,
so joint-limit interference is caught too. Mounts are bolted to the plate:
mount–mount pairs of different legs never change, so they are decided once.

A design variant (design/) moves parts rigidly without copying meshes: the
scene's rest transforms (mesh -> CAD) are composed into every placement,
so a part's BVH, built once on its mesh, serves every variant that moves
it (cache: BVHs, kept by the caller across colliders).

check(state)  every contact and every clearance under the margin: the
              report (inspection, heat maps)
distance(i, k, tf)  one pair's mesh distance and closest points
With joint tables (space/limits.py) the pairs one joint alone moves are
decided by that joint's angle instead of the meshes.
"""

from __future__ import annotations

import threading

import coal
import numpy as np

from twin.tessellation import SLACK_MAX

from . import nbbroad
from .bvh import BVHs, _bvh, _has_area
from .depth import depth
from .kin import bearing
from .mounted import carried
from .pairs import classifier, decider, pair_kind
from .platform import Placement
from .scene import Scene
from .tritri import segments

CLEAR = 1.5  # mm: least clearance between parts that do not touch by design (deliberate gaps are 2 mm)
SLACK = 2 * SLACK_MAX  # mm: each collision triangle lies within SLACK_MAX of its true surface (measured against a
# finer tessellation, the build refuses a part past it: twin/deflection.py), so a clearance on the meshes is decided at
# margin + SLACK (check, probe): CLEAR holds between the true surfaces. A pair is decided at margin + its two
# parts' measured slack (Collider.pslack, at most SLACK; SLACK_RULE). Self pairs (same leg, designed contact)
# ignore the margin: a pad there would read the mated faces as a hit.
SLACK_RULE = 2  # how a pair's slack is set (2: its parts' measured; 1: SLACK each), signed (space/limits.py slacked)

ZONE = {"radial": 14.0, "axial": 55.0}  # mm: 608 bearing seat r 11.05 + margin; yoke bearings 48 mm off center
MAX_SEGS = 400  # contact segments kept per pair (all are counted, and centered)
ALL = 1 << 20  # contacts asked of coal: every intersecting triangle pair
_NONE = np.zeros((0, 3))
_NONE.flags.writeable = False
_TLS = threading.local()  # coal's requests and results, reused per thread (a fresh pair costs ~1 µs a query)
I3, Z3 = np.eye(3), np.zeros(3)


def on_meshes(margin: float, slack: float | None = None) -> float:
    """A clearance between the true surfaces as a pair's meshes must keep it (slack: the pair's, Collider.pslack,
    as reports carry it; None: the most, SLACK, read now: tests/jsfixture.py js_meshes); every comparison of a
    mesh distance with a margin goes through this."""
    return margin + (SLACK if slack is None else slack)


def _queries():
    q = getattr(_TLS, "q", None)
    if q is None:
        within, contacts = coal.CollisionRequest(), coal.CollisionRequest()
        within.num_max_contacts, within.enable_contact = 1, False
        contacts.num_max_contacts, contacts.enable_contact = ALL, False
        q = _TLS.q = (within, contacts, coal.CollisionResult(), coal.DistanceRequest(), coal.DistanceResult())
    return q


class Collider:
    def __init__(self, scene: Scene, zone: dict = ZONE, cache: BVHs | None = None):
        """cache: BVHs shared by the colliders of design variants (a BVH is
        8 ms per part: 2.1 s of the twin's 3.3 s build)."""
        rig, self.rig, self.zone, self.catalog = scene.rig, scene.rig, zone, scene.catalog
        rest = scene.rest or {}
        classify, place = classifier(rig), Placement(rig)
        self.placement: Placement = place
        if getattr(scene, "render", False) and SLACK:  # (design variants: collision meshes)
            raise ValueError("the page's meshes (render) are decided only at SLACK 0 (tests/jsfixture.py js_meshes)")
        self.parts = []
        for e in scene.catalog["parts"]:
            if e.get("collide") is False:  # enclosed by another part that is tested (gearbox internals)
                continue
            mesh = scene.meshes.get(e["id"])
            if mesh is None:
                raise ValueError(f"no mesh for part {e['id']} ({e['name']})")
            bvh, area = cache(mesh) if cache is not None else (None, _has_area(mesh))
            if not area:
                raise ValueError(f"part {e['id']} ({e['name']}): mesh has no facet with area")
            bvh = bvh or _bvh(mesh.V, mesh.F)
            Rr, tr = rest.get(e["id"], (I3, Z3))
            self.parts.append({"id": e["id"], "name": e["name"], "m": classify(e["id"], e["name"]),
                               "V": mesh.V, "F": mesh.F, "bvh": bvh, "slot": place.slot[e["id"]],
                               "cert": mesh.cert or (mesh.V, mesh.F, 0.0),  # space/drift.py's fast certificates
                               "slack": SLACK_MAX if mesh.S is None or not len(mesh.S) else min(float(mesh.S.max()),
                                                                                                SLACK_MAX),
                               "rest": (np.asarray(Rr, float), np.asarray(tr, float))})
        P = self.parts
        self._restR = np.array([p["rest"][0] for p in P]).reshape(-1, 3, 3)
        self._restt = np.array([p["rest"][1] for p in P]).reshape(-1, 3)
        self._moved = any(e["id"] in rest for e in scene.catalog["parts"])
        self.names = [p["name"] for p in P]
        self.slot = np.array([p["slot"] for p in P])
        lo, hi = np.array([p["V"].min(0) for p in P]), np.array([p["V"].max(0) for p in P])
        self.corners = np.stack([np.stack([np.where([a, b, c], hi[n], lo[n]) for a in (0, 1) for b in (0, 1)
                                           for c in (0, 1)]) for n in range(len(P))])  # parts×8×3
        self.joints = [[(bearing(g, n), np.array(j["dir"], float) / np.linalg.norm(j["dir"]))
                        for n, j in enumerate(g["joints"])] for g in rig["legs"]]  # each bearing zone's center, axis
        for p in P:  # joints whose zone holds the whole part: it can only touch the far side in there
            m = p["m"]
            p["zone_of"] = {j for j in (m.chain - 1, m.chain) if self._inside(self.cad(p), m.leg, j)}
        pairs = []
        for i in range(len(P)):
            for k in range(i + 1, len(P)):
                A, B = P[i]["m"], P[k]["m"]
                kind = pair_kind(A, B)
                if not kind:
                    continue
                by = decider(A, B, rig)
                joint = by[1] if by and by[2] else -1
                if joint >= 0 and (joint in P[i]["zone_of"] or joint in P[k]["zone_of"]):
                    continue  # a part wholly inside that joint's zone touches only inside it
                pairs.append((i, k, kind, joint, bool(by and not by[2])))
        self.pairs = pairs
        self.I = np.array([p[0] for p in pairs], np.int64)
        self.K = np.array([p[1] for p in pairs], np.int64)
        self._all = np.arange(len(pairs), dtype=np.int64)
        self.joint = np.array([p[3] for p in pairs])
        self.partner = np.array([p[4] for p in pairs])
        self.mount = np.array([p[2] == "mount-mount" for p in pairs])
        self.is_self = np.array([p[2] == "self" for p in pairs], bool)
        s = np.array([p["slack"] for p in P])
        self._ps, self._bases = s[self.I] + s[self.K], {}
        self._rigid, self._pair_of = {}, None

    @property
    def pslack(self) -> np.ndarray:
        """Each pair's slack (mm): its parts' farthest triangles' (twin/deflection.py), at most SLACK (read now)."""
        return np.minimum(self._ps, SLACK)

    def bases(self, margin: float) -> np.ndarray:
        """Each pair's clearance on the meshes for margin between the true surfaces (self pairs: 0)."""
        key = (margin, SLACK)
        if key not in self._bases:
            self._bases[key] = np.where(self.is_self, 0.0, margin + self.pslack)
        return self._bases[key]

    def _inside(self, V, leg, j) -> bool:
        if leg < 0 or not 0 <= j < len(self.joints[leg]):
            return False
        p, w = self.joints[leg][j]
        v = V - p
        a = v @ w
        return bool((np.abs(a) <= self.zone["axial"]).all()
                    and (np.linalg.norm(v - a[:, None] * w, axis=1) <= self.zone["radial"]).all())

    @staticmethod
    def cad(p) -> np.ndarray:
        """A part's vertices in CAD coordinates (its rest move applied)."""
        R, t = p["rest"]
        return p["V"] @ R.T + t

    def in_zone(self, x, leg, j, state):
        """Points x (n×3, world) inside the bearing zone of joint j of `leg`
        (its axis moves with the distal body, chain body j)."""
        p, w = self.joints[leg][j]
        R, t = state.leg_T(leg, j)
        v = x - (R @ p + t)
        w = R @ w
        a = v @ w
        return (np.abs(a) <= self.zone["axial"]) & (np.linalg.norm(v - a[:, None] * w, axis=1) <= self.zone["radial"])

    def placed(self, state):
        """Every part's world transform from its mesh (R parts×3×3, t parts×3)."""
        R, t = state.R[self.slot], state.t[self.slot]
        if not self._moved:
            return R, t
        return R @ self._restR, np.einsum("pij,pj->pi", R, self._restt) + t

    def boxes(self, R, t, pad):
        """Every part's world box grown by pad (scalar or per part) -> (lo, hi) parts×3 (space/nbbroad.py)."""
        return nbbroad.place(R, t, self.corners, np.broadcast_to(np.asarray(pad, float), (len(R),)))

    def candidates(self, R, t, margin, pad=None, among=None):
        """Pairs (of `among`, indices into pairs; None: all) whose world boxes,
        each grown by margin/2 + its pad, overlap -> indices into pairs."""
        lo, hi = self.boxes(R, t, margin / 2 + (0 if pad is None else pad))
        n = self._all if among is None else np.asarray(among, np.int64)
        return nbbroad.overlapping(self.I, self.K, n, lo, hi)

    def contacts(self, i, k, joint, R, t, state, tf):
        """Penetrating contact segments of parts i, k (world), outside the
        bearing zone of `joint` (≥ 0: adjacent bodies) -> (start, end)."""
        _, req, res, _, _ = _queries()
        res.clear()
        coal.collide(self.parts[i]["bvh"], tf[i], self.parts[k]["bvh"], tf[k], req, res)
        if not res.isCollision():
            return _NONE, _NONE
        cs = res.getContacts()
        b1, b2 = np.array([c.b1 for c in cs]), np.array([c.b2 for c in cs])
        A, B = self.parts[i], self.parts[k]
        Ta = A["V"][A["F"][b1]] @ R[i].T + t[i]
        Tb = B["V"][B["F"][b2]] @ R[k].T + t[k]
        s, e, hit = segments(Ta, Tb)  # zero-area facets (the GLB has a few) come back as no hit
        s, e = s[hit], e[hit]
        if joint >= 0 and len(s):
            leg = A["m"].leg
            keep = ~(self.in_zone(s, leg, joint, state) & self.in_zone(e, leg, joint, state))
            s, e = s[keep], e[keep]
        return s, e

    def distance(self, i, k, tf):
        """Exact mesh distance of parts i and k and the closest points (world)."""
        req, res = _queries()[3:]
        res.clear()
        coal.distance(self.parts[i]["bvh"], tf[i], self.parts[k]["bvh"], tf[k], req, res)
        return res.min_distance, np.array(res.getNearestPoint1()), np.array(res.getNearestPoint2())

    def within(self, i, k, tf, margin) -> bool:
        """Any point of parts i and k closer than margin (a contact included)?"""
        req, _, res, _, _ = _queries()
        req.security_margin = margin
        res.clear()
        coal.collide(self.parts[i]["bvh"], tf[i], self.parts[k]["bvh"], tf[k], req, res)
        return res.isCollision()

    def _transforms(self, R, t, cand):
        """coal transforms of the parts in pairs `cand` (others None)."""
        tf: list[coal.Transform3s | None] = [None] * len(R)
        for n in np.unique(np.concatenate([self.I[cand], self.K[cand]])) if len(cand) else []:
            tf[n] = coal.Transform3s(R[n], t[n])
        return tf

    def pair(self, n, R, t, state, tf, margin):
        """Pair n -> a collision {a, b, kind, count, segs, center[, leg, bearing]},
        a clearance {a, b, kind, d, pa, pb} under margin (not for self pairs), or None."""
        i, k, kind, joint, _ = self.pairs[n]
        if kind == "self" or self.within(i, k, tf, 0.0):
            s, e = self.contacts(i, k, joint, R, t, state, tf)
            if len(s):
                out = {"a": self.names[i], "b": self.names[k], "kind": kind, "count": len(s),
                       "segs": np.concatenate([s, e], 1)[:MAX_SEGS], "center": (s + e).mean(0) / 2}
                if joint >= 0:
                    out.update(leg=self.parts[i]["m"].leg, bearing=joint)
                return out
            if kind == "self":
                return None
        if not self.within(i, k, tf, margin):
            return None
        d, pa, pb = self.distance(i, k, tf)
        return {"a": self.names[i], "b": self.names[k], "kind": kind, "d": max(d, 0.0), "pa": pa, "pb": pb} \
            if d < margin else None

    def depth(self, state, a: str, b: str) -> float:
        """How deep parts a and b (names, as a pair reports them) are into each other (space/depth.py)."""
        if self._pair_of is None:
            self._pair_of = {(self.names[i], self.names[k]): n for n, (i, k, *_) in enumerate(self.pairs)}
        return depth(self, state, self._pair_of[(a, b)])

    def subset(self, only) -> np.ndarray:
        """Indices of the pairs only(A, B, kind) keeps (for check's `subset`)."""
        return np.array([n for n, (i, k, kind, _, _) in enumerate(self.pairs)
                         if only(self.parts[i], self.parts[k], kind)], int)

    def check(self, state, margin: float = CLEAR, limits=None, subset=None):
        """The full report at a placement state -> {collisions, near (closest
        first), min_clearance}. limits (space/limits.py) decides the pairs one
        joint alone moves by that joint's angle; subset (pair indices, from
        subset(only)) tests only those."""
        partners = bool(limits is not None and limits.partners and limits.margin == margin)
        base, ps = self.bases(margin), self.pslack  # the true surfaces keep margin
        R, t = self.placed(state)
        cand = self.candidates(R, t, on_meshes(margin), among=subset)
        tf = self._transforms(R, t, cand)
        collisions, near = [], []
        for n in cand:
            i, k, kind, joint, partner = self.pairs[n]
            if limits is not None and (joint >= 0 or (partner and partners)):
                continue
            res = (carried if kind == "mount-mount" else Collider.pair)(self, n, R, t, state, tf, float(base[n]))
            if res:
                res["slack"] = float(ps[n])  # the mesh distances' to the true surfaces
                (collisions if "count" in res else near).append(res)
        if limits is not None:
            collisions += limits.violations(state.leg_q, partners=partners)
        near.sort(key=lambda r: r["d"])
        return {"collisions": collisions, "near": near,
                "min_clearance": 0.0 if collisions else near[0]["d"] if near else np.inf}
