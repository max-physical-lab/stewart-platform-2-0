"""The collision report the pages draw: a pose on its own IK (from zero),
checked by the exact-mesh collider (space/collide.py) with the
joint tables, as JSON for the host to serve (host/tools/inspect.py).

  report(pose)              {ok, minClearance, collisions, near, contacts, place}
                            or {ok: False, unreachable: [legs]}
  joint(leg, joint, q_deg)  one joint turned alone from the CAD state, its two
                            bodies checked by mesh (what the joint tables sweep)

Field names and meanings (the pages read them): a collision {kind, a, b, count,
at (the contact centroid), bearing (the chain index of the joint the two
bodies share, contact inside its zone being by design; -1 otherwise), leg};
a joint stop {kind: 'joint', leg, joint, qDeg, limitDeg, a, b, at (the joint's
center)}; a near miss {kind, a, b, d mm, at (the gap's midpoint), pa, pb};
contacts [{a, b, segs: flat xyz pairs}]. place: the world transform
{R (row-major 9), t} of every part a finding names, by catalog id; a finding
with a bearing carries its zone {leg, joint, center, dir, radial, axial} at
the pose (the heat map leaves contact inside it uncolored). JSON has
no infinity: minClearance is null when nothing is within the margin.
"""

from __future__ import annotations


import numpy as np

from . import terms
from .collide import CLEAR, ZONE, Collider
from .legkin import bearing
from . import limits_load
from .limits import swept_state
from .tracked_platform import Platform
from .scene import Scene, load_scene

NEAR = 12  # near misses reported (the closest)


def _f(x, n=4):
    return [round(float(v), n) for v in np.ravel(x)]


class Inspector:
    """One collider for the pages' questions (not thread-safe: the host serializes)."""

    def __init__(self, scene: Scene | None = None):
        self.scene = scene or load_scene()
        self.rig = self.scene.rig
        self.C = Collider(self.scene)
        self.P = Platform(self.rig)
        self.id_of = {e["name"]: e["id"] for e in self.scene.catalog["parts"]}
        try:  # a stale table (other geometry): the meshes decide every pair, and the pages say so
            self.limits = limits_load.from_assets(self.rig, self.scene.catalog)
            self.stale = None
        except (OSError, ValueError) as e:
            self.limits, self.stale = None, str(e)

    def hello(self) -> dict:
        return {
            "margin": CLEAR,
            "slack": terms.SLACK,
            "zone": dict(ZONE),
            "limits": self.limits is not None,
            "stale": self.stale,
        }  # near/minClearance are mesh distances: under margin + slack

    def check(self, pose, margin: float = CLEAR):
        """(placement state, the collider's report) at pose on its own IK, or (None, {ok: False, unreachable})."""
        self.P.reset()
        r = self.P.solve(np.asarray(pose, float))
        if not r.ok:
            return None, {"ok": False, "unreachable": [int(i) for i in np.flatnonzero(~r.legs_ok)]}
        st = self.C.placement.pose_state(r)
        return st, self.C.check(st, margin, self.limits)

    def report(self, pose, margin: float = CLEAR) -> dict:
        st, rep = self.check(pose, margin)
        return rep if st is None else self.summary(st, rep)

    def joint(self, leg: int, joint: str, q_deg: float) -> dict:
        chain = self.rig["chain"]
        if joint not in chain:
            raise ValueError(f"unknown joint {joint} (one of {chain})")
        if not 0 <= leg < len(self.rig["legs"]):
            raise ValueError(f"unknown leg {leg} (0..{len(self.rig['legs']) - 1})")
        j = chain.index(joint)
        st = swept_state(self.C.placement, self.rig, leg, j, q_deg)
        sub = self.C.subset(
            lambda A, B, _k: (
                A["m"].leg == leg
                and B["m"].leg == leg
                and min(A["m"].chain, B["m"].chain) == j
                and max(A["m"].chain, B["m"].chain) == j + 1
            )
        )
        return {**self.summary(st, self.C.check(st, CLEAR, None, subset=sub)), "state": self._state(st)}

    def _joint_at(self, st, leg: int, name: str):
        j = self.rig["chain"].index(name)
        R, t = st.leg_T(leg, j)
        return R @ bearing(self.rig["legs"][leg], j) + t

    def _state(self, st) -> dict:
        """Every part's transform (catalog id -> {R, t}): a state the page draws as it is."""
        R, t = st.R, st.t
        return {pid: {"R": _f(R[s], 9), "t": _f(t[s])} for pid, s in self.C.placement.slot.items()}

    def summary(self, st, rep: dict) -> dict:
        """The collider's report at state st, as the pages read it."""
        collisions, names = [], set()
        for c in rep["collisions"]:
            if c["kind"] == "joint":
                x = {k: c[k] for k in ("kind", "leg", "joint", "qDeg", "limitDeg", "a", "b")}
                x.update(at=_f(self._joint_at(st, c["leg"], c["joint"])), bearing=self.rig["chain"].index(c["joint"]))
                x["zone"] = self._zone(st, x["leg"], x["bearing"])
            else:
                x = {
                    "kind": c["kind"],
                    "a": c["a"],
                    "b": c["b"],
                    "count": int(c["count"]),
                    "at": _f(c["center"]),
                    "bearing": int(c.get("bearing", -1)),
                }
                if x["bearing"] >= 0:
                    x["leg"] = int(c["leg"])
                    x["zone"] = self._zone(st, x["leg"], x["bearing"])
            collisions.append(x)
            names |= {c["a"], c["b"]}
        near = [
            {
                "kind": n["kind"],
                "a": n["a"],
                "b": n["b"],
                "d": round(float(n["d"]), 4),
                "at": _f((np.asarray(n["pa"]) + n["pb"]) / 2),
                "pa": _f(n["pa"]),
                "pb": _f(n["pb"]),
            }
            for n in rep["near"][:NEAR]
        ]
        names |= {n["a"] for n in near} | {n["b"] for n in near}
        contacts = [
            {"a": c["a"], "b": c["b"], "segs": _f(c["segs"])} for c in rep["collisions"] if len(c.get("segs", ()))
        ]
        R, t = self.C.placed(st)
        at = {name: n for n, name in enumerate(self.C.names)}
        place = {self.id_of[name]: {"R": _f(R[at[name]], 9), "t": _f(t[at[name]])} for name in names if name in at}
        m = rep["min_clearance"]
        return {
            "ok": True,
            "minClearance": None if not np.isfinite(m) else round(float(m), 4),
            "collisions": collisions,
            "near": near,
            "contacts": contacts,
            "place": place,
        }

    def _zone(self, st, leg: int, j: int) -> dict:
        J = self.rig["legs"][leg]["joints"][j]
        R, t = st.leg_T(leg, j)
        w = R @ np.asarray(J["dir"], float)
        return {
            "leg": leg,
            "joint": j,
            "center": _f(R @ bearing(self.rig["legs"][leg], j) + t),
            "dir": _f(w / np.linalg.norm(w), 6),
            **{k: float(v) for k, v in ZONE.items()},
        }
