"""space/bench.py's workloads: the ops (the motion space's, warmed up) and
their seeded inputs."""

from __future__ import annotations

import json

from core.paths import joint_limits_json

import numpy as np

from .collide import CLEAR, Collider
from .error import ERR
from .home import tilt
from .stops import stop_text
from . import limits_load
from .limits import Limits, sweep_limits, sweep_partners
from .scene import load_scene
from .space import Space, run, space_signature

MESH = ("collision", "clearance")
BOX = np.array([150, 150, 150, 10, 10, 20.0])  # mm, deg: the random walks' targets (z from -80): far,
# mostly translation (larger turns end most walks on a joint table, not the meshes: ~3 in 16 here)
IK_BOX = np.array([40, 40, 35, 15, 15, 30.0])  # the IK poses (z from -20): mostly reachable


class Py:
    """Scene, collider, joint tables, the design and machine spaces, warmed up."""

    def __init__(self):
        self.scene = load_scene()
        self.C = Collider(self.scene)
        self.file = json.loads(joint_limits_json().read_text())
        L = Limits(limits_load.checked(self.file), self.scene.rig, self.scene.catalog)
        self.spaces = {"design": Space(self.scene.rig, self.C, L), "machine": Space(self.scene.rig, self.C, L, err=ERR)}
        self.P = self.spaces["design"].platform()
        for sp in self.spaces.values():  # warm-up
            sp.segment(sp.platform(), [0, 0, 5, 0, 0, 0])
        self.C.check(self.C.placement.pose_state(self.P.solve([0, 0, 5, 0, 0, 0])))
        self.P.reset()

    def signature(self) -> str:
        return space_signature(self.scene.rig, self.scene.catalog, self.file, CLEAR, None)

    # the ops
    def ik(self, poses):
        out = []
        for p in poses:
            self.P.reset()
            r = self.P.solve(p)
            out.append({"ok": bool(r.ok), "q": r.q.tolist() if r.ok else None})
        return out

    def ik_many(self, poses):  # one batched attempt (Platform.solve_many)
        self.P.reset()
        return [{"ok": bool(r.ok), "q": r.q.tolist() if r.ok else None} for r in self.P.solve_many(poses)]

    def report(self, poses):
        out = []
        for p in poses:
            self.P.reset()
            r = self.P.solve(p)
            if not r.ok:
                out.append(None)
                continue
            rep = self.C.check(self.C.placement.pose_state(r))
            out.append(
                {
                    "collisions": [{k: c[k] for k in ("a", "b", "kind")} for c in rep["collisions"]],
                    "near": [{k: c[k] for k in ("a", "b", "kind", "d")} for c in rep["near"]],
                }
            )
        return out

    def check(self, poses, space):
        sp = self.spaces[space]
        Q, out = sp.platform(), []
        for p in poses:
            Q.reset()
            out.append(_stop(sp.check(Q, p)["stop"]))
        return out

    def limits(self):
        return {
            "table": sweep_limits(self.C),
            "partners": {"margin": CLEAR, "table": sweep_partners(self.C, self.spaces["design"].platform(), CLEAR)},
        }

    def reach(self, targets, space):
        sp, out = self.spaces[space], []
        for to in targets:
            Q = sp.platform()
            r = sp.segment(Q, to)
            slices = []
            for k in range(6):
                for sign in (-1, 1):
                    last = [y for y in sp.slice(Q, k, sign) if "value" in y and y["pass"] == "certify"][-1]
                    slices.append({"value": last["value"], "stop": _stop(last["stop"])})
            out.append({"pose": r["pose"].tolist(), "u": r["u"], "stop": _stop(r["stop"]), "slices": slices})
        return out

    def walks(self, targets, slices, space):
        sp = self.spaces[space]
        w = []
        for to in targets:
            r = sp.segment(sp.platform(), to)
            w.append({"pose": r["pose"].tolist(), "u": r["u"], "stop": _stop(r["stop"])})
        s = [
            {
                y["pass"]: {"value": y["value"], "stop": _stop(y["stop"])}
                for y in sp.slice(sp.platform(), a, sg)
                if "value" in y
            }
            for a, sg in slices
        ]
        return {"walks": w, "slices": s}

    def home(self, z0s, space):
        sp, out = self.spaces[space], []
        for z0 in z0s:
            r = run(tilt(sp, sp.platform(), z0))
            out.append(
                {"z0": z0, "stop": _stop(r["stop"])}
                if "stop" in r
                else {
                    "z0": z0,
                    "cone": r["cone"],
                    "area": r["area"],
                    "reach": r["reach"],
                    "worst": {"phi": r["worst"]["phi"], "stop": _stop(r["worst"]["stop"])},
                }
            )
        return out


def _stop(s):
    return None if s is None else {**s, "text": stop_text(s)}


def poses(py: Py, n: int, seed: int) -> dict:
    """n poses at the design space's boundary where meshes stop a walk from zero
    toward a random target (near contact: a part pair at the margin) and n
    halfway there (inside), from a seeded generator; walk targets too. On a
    collider of its own: the probe's memory these walks leave would favor
    the timed queries at these very poses."""
    rng = np.random.default_rng(seed)
    sp = Space(py.scene.rig, Collider(py.scene), py.spaces["design"].limits)
    near, inside, targets = [], [], []
    while len(near) < n and len(targets) < 12 * n:
        to = rng.uniform(-1, 1, 6) * BOX
        to[2] = rng.uniform(-80, BOX[2])
        targets.append(to.tolist())
        r = sp.segment(sp.platform(), to)
        if r["stop"] and r["stop"]["type"] in MESH:
            near.append(r["pose"].tolist())
            inside.append((r["pose"] / 2).tolist())
    return {"near": near, "inside": inside, "targets": targets}


def ik_poses(m: int, seed: int) -> list:
    rng = np.random.default_rng(seed)
    p = rng.uniform(-1, 1, (m, 6)) * IK_BOX
    p[:, 2] = rng.uniform(-20, IK_BOX[2], m)
    return p.tolist()
