"""What a MuJoCo trajectory meets (balance/contacts.py): where the model has
the parts, through the exact-mesh collider.

place(poses) is the IK placement of each pose walked from zero (pose 0, on
the crank branches Platform keeps), for a model's qpos: {ok, q, Tp} or
{ok: False, legs}.

Walker.run(samples, …) takes a run of the model, per sample its plate pose
and each leg's lower joints as the model has them (MJCF qpos = space q), so
a leg is where the model put it, on whichever crank branch, closed within
the model's softness (no IK: near a stretched leg the crank angle is ill-
conditioned); the upper gimbal solved from them by IK with the mount on
the plate, nearest the previous sample's, the first's walked from zero (the
model's own Rr, R2, R3 differ by its weld's softness); or with every joint
the model's (`joints`: a check of the model's own contacts judges the
meshes in the state its proxies are in). Per sample its hits: a pair
of parts closer than the margin, {a, b, kind, d} (d mm; 0: they intersect),
or a joint past its swept table (joint_limits.json), {kind: 'joint', joint,
leg, qDeg, limitDeg, a, b}: the pairs one joint alone moves are decided by
that joint's angle, as in the motion space; the rest by the meshes. A run
ends at its first sample where a joint not `enforced` is past its table, or
two parts intersect that are not a `handled` pair (the model stops those
itself, within its contact softness): what a model that let parts pass did
next is not the machine's.
"""

from __future__ import annotations

import json

import numpy as np

from .collide import Collider
from .kin import compose, pose_T
from .limits import Limits
from .platform import Placement, Platform
from .scene import ASSETS, load_scene


def place(poses, rig: dict | None = None) -> list[dict]:
    """Each pose's placement, walked from zero: {ok, q 6×6 rad, Tp {R, t}} or {ok: False, legs}."""
    P = Platform(rig or json.loads((ASSETS / "rig.json").read_text()))
    out = []
    for pose in poses:
        P.reset()
        r = P.solve(pose)
        out.append({"ok": True, "q": r.q.tolist(), "Tp": {"R": r.Tp[0].tolist(), "t": r.Tp[1].tolist()}}
                   if r.ok else {"ok": False, "legs": [i for i, ok in enumerate(r.legs_ok) if not ok]})
    return out


def _key(a: str, b: str) -> tuple:
    return (a, b) if a < b else (b, a)


class Walker:
    """The collider and the joint tables over model runs (one per process: coal holds the GIL)."""

    def __init__(self, scene=None):
        scene = scene or load_scene()
        self.P, self.placement, self.C = Platform(scene.rig), Placement(scene.rig), Collider(scene)
        self.limits = Limits(json.loads((ASSETS / "joint_limits.json").read_text()), scene.rig, scene.catalog)

    def state(self, pose, low, prev):
        """The placement state of a model sample: plate at pose, legs at their lower joints low (6×3)."""
        P = self.P
        Tp = pose_T(pose, P.center)
        mounts = compose((Tp[0][None], Tp[1][None]), P.mounts)
        q, ok = P.legs.gimbal(low, mounts, prev)
        if not ok.all():
            i = int(np.flatnonzero(~ok)[0])
            raise ValueError(f"leg {i}: no gimbal angles for the rod at {list(low[i])}")
        R, t = P.legs.forward(q)
        R = np.concatenate([R[:, :5], mounts[0][:, None]], 1)
        t = np.concatenate([t[:, :5], mounts[1][:, None]], 1)
        return self.placement.state(compose(Tp, P.home), (R, t), q)

    def joints(self, pose, q):
        """The placement state of a model sample with every joint its own (q 6×6): the plate at pose, each leg's
        bodies where its chain puts them (the mount off the plate by the weld's softness), as MuJoCo has them."""
        R, t = self.P.legs.forward(q)
        return self.placement.state(compose(pose_T(pose, self.P.center), self.P.home), (R, t), q)

    def run(self, samples, margin: float, enforced=(), handled=()) -> list[dict]:
        """samples [{pose, q: [[A, Rc, R1, …] per leg] rad} or {pose, joints: 6×6 rad}] -> per sample {hits}, cut at
        the first stop."""
        if not margin > 0:
            raise ValueError("runs want a margin > 0 (mm)")
        enforced, handled = set(enforced), {_key(a, b) for a, b in handled}
        stops = lambda h: (h["joint"] not in enforced if h["kind"] == "joint"  # noqa: E731
                           else h["d"] == 0 and _key(h["a"], h["b"]) not in handled)
        self.P.reset()
        prev = self.P.solve(samples[0]["pose"]).q  # where not ok: the state it kept
        out = []
        for s in samples:
            if "joints" in s:  # every joint the model's: the mount where its chain puts it
                st = self.joints(s["pose"], np.asarray(s["joints"], float))
            else:
                st = self.state(s["pose"], np.asarray([q[:3] for q in s["q"]], float), prev)
            prev = st.leg_q
            rep = self.C.check(st, margin=margin, limits=self.limits)
            hits = [c if c["kind"] == "joint" else {"a": c["a"], "b": c["b"], "kind": c["kind"], "d": 0.0}
                    for c in rep["collisions"]]
            hits += [{"a": n["a"], "b": n["b"], "kind": n["kind"], "d": float(n["d"])} for n in rep["near"]]
            out.append({"hits": hits})
            if any(map(stops, hits)):
                break
        return out
