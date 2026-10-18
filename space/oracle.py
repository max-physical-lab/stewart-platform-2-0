"""An independent check of the motion space's certificates: not the walk's
chain of bounds over the ball's states (space/error.py, space/drift.py, space/probe.py)
but brute force over the real error ball — {translation Δc, rotation θ
about the plate's rotation center: |Δc| + ρθ ≤ e}, not the cross-polytope
the twelve extremes span. Its boundary, sampled (ball):
  T  the translation sphere |Δc| = e, n directions (a Fibonacci sphere)
  R  the rotation sphere θ = e/ρ, n axes
  M  n mixes on the boundary: |Δc| = λe, θ = (1 − λ)e/ρ, λ uniform, random
     directions and axes
  X  the twelve extremes
At each sample: the IK on the platform's branch (from the pose's joints),
then the full exact check (every pair, the joint tables, the design
clearance). A pose's ball is clean if every sample is. Paths (polylines
from zero, every point of each segment certified) are walked by the
platform's own IK and checked at their vertices and at points between.

  certified(doc, tasks)  the motion space's claims: every task's certified
                         path, home's cone (each direction to the cone), and
                         each ball's balance cap (each push azimuth)
  Oracle.path(path)      the first failure along it, or None
  disputed / final       space/parity.py's: the segment where the JS stopped
                         short of a Python path, a task's final pose
Sampled, not proven: what it reports is evidence against a bound that was
wrong, never a certificate. Only the ball's boundary is sampled: a quantity
linear in the error is least there, but a clearance is not (a part through
a thin wall can be closest inside the ball).
"""

from __future__ import annotations

import json
import math

import numpy as np

from .collide import CLEAR, Collider
from .error import ERR, extremes
from .kin import pose_T, wrap
from .limits import Limits
from .scene import ASSETS, load_scene
from .space import Space

N, N_PATH = 600, 200  # samples per family (T, R, M): at a final pose, along a path
STEP = 5.0  # mm / deg between a path's checked points
WALK = 1.0  # mm / deg: the IK walked in steps this long between them


def fib(n: int) -> np.ndarray:
    i = np.arange(n) + 0.5
    phi, th = np.arccos(1 - 2 * i / n), np.pi * (1 + 5 ** 0.5) * i
    return np.stack([np.cos(th) * np.sin(phi), np.sin(th) * np.sin(phi), np.cos(phi)], 1)


def _turn(w, a) -> np.ndarray:
    w = np.asarray(w, float) / np.linalg.norm(w)
    K = np.array([[0, -w[2], w[1]], [w[2], 0, -w[0]], [-w[1], w[0], 0]])
    return np.eye(3) + math.sin(a) * K + (1 - math.cos(a)) * K @ K


def _euler(M) -> np.ndarray:  # pose_T's: R = Rz(yaw)·Ry(pitch)·Rx(roll)
    return np.degrees([math.atan2(M[2, 1], M[2, 2]), -math.asin(max(-1.0, min(1.0, M[2, 0]))),
                       math.atan2(M[1, 0], M[0, 0])])


def ball(pose, center, err, n: int, seed: int = 0) -> tuple[np.ndarray, list]:
    """Samples of the error ball's boundary around `pose` -> (m×6 poses, tags)."""
    pose, e, rho = np.asarray(pose, float), float(err["e"]), float(err["rho"])
    R0 = pose_T(pose, center)[0]
    rng = np.random.default_rng(seed)

    def at(dc, w, a):  # a turn a about axis w through the moved rotation center, then dc
        p = pose.copy()
        p[:3] += dc
        if a:
            p[3:] = pose[3:] + np.degrees(wrap(np.radians(_euler(_turn(w, a) @ R0) - pose[3:])))
        return p

    out, tags = [], []
    for k, u in enumerate(fib(n)):
        out.append(at(e * u, None, 0.0)), tags.append(f"T{k}")
    for k, w in enumerate(fib(n)):
        out.append(at(np.zeros(3), w, e / rho)), tags.append(f"R{k}")
    for k in range(n):
        lam, u, w = rng.uniform(), rng.normal(size=3), rng.normal(size=3)
        out.append(at(lam * e * u / np.linalg.norm(u), w, (1 - lam) * e / rho)), tags.append(f"M{k}")
    X = extremes(pose, center, err)
    return np.vstack([np.array(out), X]), tags + [f"X{k}" for k in range(12)]


def certified(doc: dict, tasks: dict) -> list:
    """The motion space's claims as (label, polyline from zero): every point
    of every segment certified."""
    from balance.envelope import balance_pose
    home = np.array(doc["home"]["pose"], float)
    z = np.zeros(6)
    out = [(t["task"], [np.asarray(q, float) for q in t["path"]]) for t in tasks["tasks"]]
    cone = doc["home"]["cone"]
    for k in range(24):
        phi = 2 * math.pi * k / 24
        out.append((f"home cone φ {15 * k}°", [z, home, home + [0, 0, 0, cone * math.cos(phi), cone * math.sin(phi), 0]]))
    for name, b in doc["home"].get("balance", {}).get("balls", {}).items():
        c, n = np.array([0, 0, b["pivot"]]), doc["home"]["balance"]["directions"]
        for k in range(n):
            push = 360 * k / n
            th = np.arange(0, b["cap"], doc["home"]["balance"]["step"]).tolist() + [b["cap"]]
            out.append((f"{name} cap push {push:g}°", [z, home, *(balance_pose(home, c, t, push) for t in th[1:])]))
    return out


class Oracle:
    def __init__(self, err=ERR):
        scene = load_scene()
        self.limits = Limits(json.loads((ASSETS / "joint_limits.json").read_text()), scene.rig, scene.catalog)
        self.C = Collider(scene)
        self.space = Space(scene.rig, self.C, self.limits, err=err)
        self.err = err

    def at(self, P, n: int = N):
        """The first failure in the ball around P's pose (on its branch) ->
        (text or None, the least clearance seen, samples)."""
        X, tags = ball(P.last(), P.center, self.err, n)
        worst = math.inf
        for k, (r, tag, x) in enumerate(zip(P.solve_many(X), tags, X)):
            if not r.ok:
                return f"{tag} {np.round(x - P.last(), 4).tolist()}: leaves the IK (legs {np.flatnonzero(~r.legs_ok).tolist()})", worst, k + 1
            rep = self.C.check(self.C.placement.pose_state(r), CLEAR, self.limits)
            if rep["collisions"] or rep["near"]:
                x_ = (rep["collisions"] or rep["near"])[0]
                what = f"{x_['a']} × {x_['b']} {x_['d']:.3f} mm" if "d" in x_ else \
                    f"L{x_['leg']} {x_['joint']} {x_['qDeg']:.4f}° past its table's {x_['limitDeg']:.4f}° " \
                    f"({x_.get('a', '')} × {x_.get('b', '')})" if "joint" in x_ else f"{x_.get('a')} × {x_.get('b')} touching"
                return f"{tag}: {what}", min(worst, rep["min_clearance"]), k + 1
            worst = min(worst, rep["min_clearance"])
        return None, worst, len(X)

    def path(self, path, n: int = N_PATH, n_end: int = N, step: float = STEP, skip: int = 0, end: bool = False):
        """Walk a certified polyline from zero with the platform's IK (WALK
        steps) and check the ball every `step` along it (n_end samples per
        family at its end; the first `skip` segments only walked; end: only
        the end checked, the polyline a way to its branch, not a claim) ->
        (the first failure 'at <pose>: …' or None, the least clearance, samples)."""
        P = self.space.platform()
        pts = [np.asarray(q, float) for q in path]
        worst, total = math.inf, 0

        def check(q, m):
            nonlocal worst, total
            why, w, k = self.at(P, m)
            worst, total = min(worst, w), total + k
            return f"at {np.round(q, 3).tolist()}: {why}" if why else None

        for s in range(1, len(pts)):
            a, b = pts[s - 1], pts[s]
            span = float(np.abs(b - a).max())
            m = max(1, math.ceil(span / step)) if s > skip and not end else 1
            if s == skip + 1 and not end and (why := check(a, n)):
                return why, worst, total
            for j in range(1, m + 1):
                u0, u1 = (j - 1) / m, j / m
                for u in np.linspace(u0, u1, max(2, math.ceil((u1 - u0) * span / WALK) + 1))[1:]:
                    if not P.solve(a + u * (b - a)).ok:
                        return f"at {np.round(a + u * (b - a), 3).tolist()}: the path leaves the IK", worst, total
                last = s == len(pts) - 1 and j == m
                if (last or s > skip and not end) and (why := check(b if j == m else a + u1 * (b - a), n_end if last else n)):
                    return why, worst, total
        return None, worst, total

    def disputed(self, task: dict, walk: dict):
        """Where the JS walk of a Python path stopped: the ball clean along that segment."""
        if walk["reached"] + 1 >= len(task["path"]):
            return f"the JS walked the whole path but ended {walk['pose']}, not at the task's pose"
        seg = [*task["path"][: walk["reached"] + 1], walk["pose"], task["path"][walk["reached"] + 1]]
        return self.path(seg, step=2.0, skip=walk["reached"])[0]

    def refute(self, paths, skip=None):
        """The failure on the first of `paths` (polylines from zero) the IK
        walks, or None (also where none walks: nothing shown). skip None: only
        its end is the claim (a pose the JS certified, reached here on a
        straight line it never claimed); else every point past its first
        `skip` segments (a cone: the walk from its base, not the way there)."""
        for path in paths:
            why = self.path(path, end=skip is None, skip=skip or 0)[0]
            if not (why and why.endswith("the path leaves the IK")):
                return why
        return None

    def final(self, task: dict):
        return self.path(task["path"], step=math.inf)[0]
