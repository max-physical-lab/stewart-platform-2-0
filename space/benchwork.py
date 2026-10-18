"""The Python side of space/bench.py's workloads (space/bench.mjs is the JS
side, op for op), the shared inputs, and how two answers are compared."""

from __future__ import annotations

import json
import math

import numpy as np

from .collide import CLEAR, Collider
from .error import ERR
from .home import tilt
from .kinematic import stop_text
from .limits import Limits, sweep_limits, sweep_partners
from .parity import limits_gate
from .scene import ASSETS, load_scene
from .space import TOL, Space, run, space_signature

MESH = ("collision", "clearance")
BOX = np.array([150, 150, 150, 10, 10, 20.0])  # mm, deg: the random walks' targets (z from -80): far,
# mostly translation (larger turns end most walks on a joint table, not the meshes: ~3 in 16 here)
IK_BOX = np.array([40, 40, 35, 15, 15, 30.0])  # the IK poses (z from -20): mostly reachable


class Py:
    """Scene, collider, joint tables, the design and machine spaces, warmed up."""

    def __init__(self):
        self.scene = load_scene()
        self.C = Collider(self.scene)
        self.file = json.loads((ASSETS / "joint_limits.json").read_text())
        L = Limits(self.file, self.scene.rig, self.scene.catalog)
        self.spaces = {"design": Space(self.scene.rig, self.C, L), "machine": Space(self.scene.rig, self.C, L, err=ERR)}
        self.P = self.spaces["design"].platform()
        for sp in self.spaces.values():  # warm-up, the same as space/bench.mjs's
            sp.segment(sp.platform(), [0, 0, 5, 0, 0, 0])
        self.C.check(self.C.placement.pose_state(self.P.solve([0, 0, 5, 0, 0, 0])))
        self.P.reset()

    def signature(self) -> str:
        return space_signature(self.scene.rig, self.scene.catalog, self.file, CLEAR, None)

    # the ops: the same arguments and answers as space/bench.mjs's
    def ik(self, poses):
        out = []
        for p in poses:
            self.P.reset()
            r = self.P.solve(p)
            out.append({"ok": bool(r.ok), "q": r.q.tolist() if r.ok else None})
        return out

    def ik_many(self, poses):  # Python only: one batched attempt (Platform.solve_many)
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
            out.append({"collisions": [{k: c[k] for k in ("a", "b", "kind")} for c in rep["collisions"]],
                        "near": [{k: c[k] for k in ("a", "b", "kind", "d")} for c in rep["near"]]})
        return out

    def check(self, poses, space):
        sp = self.spaces[space]
        Q, out = sp.platform(), []
        for p in poses:
            Q.reset()
            out.append(_stop(sp.check(Q, p)["stop"]))
        return out

    def limits(self):
        return {"table": sweep_limits(self.C), "partners": {"margin": CLEAR, "table": sweep_partners(
            self.C, self.spaces["design"].platform(), CLEAR)}}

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
        s = [{y["pass"]: {"value": y["value"], "stop": _stop(y["stop"])} for y in sp.slice(sp.platform(), a, sg)
              if "value" in y} for a, sg in slices]
        return {"walks": w, "slices": s}

    def home(self, z0s, space):
        sp, out = self.spaces[space], []
        for z0 in z0s:
            r = run(tilt(sp, sp.platform(), z0))
            out.append({"z0": z0, "stop": _stop(r["stop"])} if "stop" in r else {
                "z0": z0, "cone": r["cone"], "area": r["area"], "reach": r["reach"],
                "worst": {"phi": r["worst"]["phi"], "stop": _stop(r["worst"]["stop"])}})
        return out


def _stop(s):
    return None if s is None else {**s, "text": stop_text(s)}


def poses(py: Py, n: int, seed: int) -> dict:
    """n poses at the design space's boundary where meshes stop a walk from zero
    toward a random target (near contact: a part pair at the margin) and n
    halfway there (inside), from a seeded generator; walk targets too. On a
    collider of its own: the probe's memory these walks leave would favor
    the Python side's timed queries at these very poses."""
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


# agreement: each -> (ok, text)
def agree_ik(a, b):
    same = sum(x["ok"] == y["ok"] for x, y in zip(a, b))
    dq = max((float(np.abs(np.subtract(x["q"], y["q"])).max()) for x, y in zip(a, b) if x["ok"] and y["ok"]),
             default=0.0)
    return same == len(a) and dq < 1e-9, (f"ok flags {same}/{len(a)} equal ({sum(x['ok'] for x in a)} solved), "
                                          f"max |Δq| {dq:.1e} rad")


def agree_report(a, b):
    col = near_only = 0
    dd, odd = 0.0, []
    for x, y in zip(a, b):
        if (x is None) != (y is None):
            return False, "a pose solved on one side only"
        if x is None:
            continue
        key = lambda c: (c["a"], c["b"], c["kind"])  # noqa: E731
        col += {key(c) for c in x["collisions"]} != {key(c) for c in y["collisions"]}
        nx, ny = {key(c): c["d"] for c in x["near"]}, {key(c): c["d"] for c in y["near"]}
        for k in nx.keys() & ny.keys():
            dd = max(dd, abs(nx[k] - ny[k]))
        for k in nx.keys() ^ ny.keys():
            near_only += 1
            odd.append(round((nx | ny)[k], 4))
    ok = col == 0 and near_only == 0 and dd < 1e-3
    return ok, (f"collision sets differ at {col} poses; near pairs on one side only {near_only}"
                f"{f' (d {odd[:4]})' if odd else ''}; max |Δd| {dd:.1e} mm")


def _parts(s):
    if s is None:
        return None
    if s["type"] in MESH:
        return (s["type"], s.get("a"), s.get("b"))
    if s["type"] == "joint":
        return ("joint", s.get("leg"), s.get("joint"))
    return (s["type"],)


def agree_check(a, b):
    verdict = sum((x is None) == (y is None) for x, y in zip(a, b))
    parts = sum(_parts(x) == _parts(y) for x, y in zip(a, b))
    feasible = sum(x is None for x in a)
    return verdict == len(a) and parts == len(a), (f"verdicts {verdict}/{len(a)} equal ({feasible} feasible), "
                                                   f"stops (type, parts) {parts}/{len(a)}")


def agree_limits(a, b):
    fails = limits_gate(a, b)
    return not fails, "joint_limits equal" if not fails else f"{len(fails)} differences: {fails[:2]}"


def _ends(xs, ys, tol):
    """max |Δ| of walk ends (scaled by the tolerance), stops matching."""
    worst, stops = 0.0, 0
    if len(xs) != len(ys):
        raise ValueError(f"{len(xs)} answers against {len(ys)}")
    for x, y in zip(xs, ys):
        worst = max(worst, float((np.abs(np.subtract(x["pose"], y["pose"])) / tol).max()))
        stops += _parts(x["stop"]) == _parts(y["stop"])
    return worst, stops


def agree_walks(a, b, axes, tol=TOL):
    """axes: each slice's (its ends within 2·TOL of that axis)."""
    w, ws = _ends(a["walks"], b["walks"], tol)
    sv, ss, n, far = 0.0, 0, 0, 0.0
    if len(a["slices"]) != len(b["slices"]) or any(x.keys() != y.keys() for x, y in zip(a["slices"], b["slices"])):
        return False, "other slices or passes"
    for axis, x, y in zip(axes, a["slices"], b["slices"]):
        for name in x:
            n += 1
            d = abs(x[name]["value"] - y[name]["value"])
            sv, far = max(sv, d), max(far, d / tol[axis])
            ss += _parts(x[name]["stop"]) == _parts(y[name]["stop"])
    ok = w <= 2 and ws == len(a["walks"]) and ss == n and far <= 2
    return ok, (f"walk ends within {w:.2f}·TOL, stops {ws}/{len(a['walks'])}; slice ends max |Δ| {sv:.4f}, "
                f"stops {ss}/{n}")


def agree_reach(a, b, tol=TOL):
    """Each target's 12 slices: axis k at 2k (−) and 2k + 1 (+)."""
    w, ws = _ends(a, b, tol)
    d = [abs(x["value"] - y["value"]) for r, s in zip(a, b) for x, y in zip(r["slices"], s["slices"])]
    far = max(abs(x["value"] - y["value"]) / tol[n // 2] for r, s in zip(a, b)
              for n, (x, y) in enumerate(zip(r["slices"], s["slices"])))
    st = sum(_parts(x["stop"]) == _parts(y["stop"]) for r, s in zip(a, b) for x, y in zip(r["slices"], s["slices"]))
    ok = w <= 2 and ws == len(a) and far <= 2 and st == len(d)
    return ok, (f"walk ends within {w:.2f}·TOL, stops {ws}/{len(a)}; {len(d)} slice ends: max |Δ| {max(d):.3f} "
                f"(median {float(np.median(d)):.3f}), stops {st}/{len(d)}")


def agree_home(a, b):
    worst, stops, reached = 0.0, 0, 0
    if len(a) != len(b):
        raise ValueError(f"{len(a)} bases against {len(b)}")
    for x, y in zip(a, b):
        if ("stop" in x) != ("stop" in y):
            return False, f"z0 {x['z0']}: reached on one side only"
        if "reach" in x:
            worst = max(worst, float(np.abs(np.subtract(x["reach"], y["reach"])).max()))
            stops += _parts(x["worst"]["stop"]) == _parts(y["worst"]["stop"])
            reached += 1
    cones = ", ".join(f"{x['z0']}: {x.get('cone', math.nan):.3f}/{y.get('cone', math.nan):.3f}" for x, y in zip(a, b))
    return worst <= 0.02 and stops == reached, (f"cones (py/js) {cones}°; per direction max |Δ| {worst:.4f}°, "
                                               f"worst stops {stops}/{reached}")
