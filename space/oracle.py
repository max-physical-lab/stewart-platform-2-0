"""An independent check of the motion space's certificates (space/parity.py):
not the walk's chain of bounds (space/probe.py, space/drift.py) but brute
force — exact distances and the joint tables at many poses of the error
ball, which the walk only bounds to first order from its 12 extremes.

  disputed(task, walk)  where the JS walk of a Python path stopped short:
                        along that segment (41 points), at 412 poses of the
                        ball around each (its 12 extremes, 400 convex mixes
                        of them: the ball is their hull), the pair the JS
                        names keeps its base (the margin; 0 for a self pair),
                        or its joint stays within its table
  final(task)           at a task's certified pose and its 12 extremes, the
                        full exact check (every pair, the joint tables) is clean
Each returns a failure text, or None. Sampled, not proven: what it reports
is evidence against a bound that was wrong, never a certificate.
"""

from __future__ import annotations

import json

import numpy as np

from .collide import CLEAR, Collider
from .error import ERR, extremes
from .extent import follow
from .limits import Limits
from .scene import ASSETS, load_scene
from .space import Space, run

POINTS, MIXES = 41, 400


class Oracle:
    def __init__(self, err=ERR):
        scene = load_scene()
        self.limits = Limits(json.loads((ASSETS / "joint_limits.json").read_text()), scene.rig, scene.catalog)
        self.C = Collider(scene)
        self.space = Space(scene.rig, self.C, self.limits, err=err)
        self.err = err
        self.W = np.vstack([np.eye(12), np.random.default_rng(0).dirichlet(np.full(12, 0.3), MIXES)])

    def _at(self, path):
        """A platform walked along a certified path (its IK branch), or None if it does not get there."""
        P = self.space.platform()
        f = run(follow(self.space, P, [np.zeros(6), *path[1:]]))
        return P if f["reached"] == len(path) - 1 else None

    def _ball(self, P):
        """IK reports of the ball's sample poses around P's pose (on its branch); None where one fails."""
        reps = P.solve_many(self.W @ extremes(P.last(), P.center, self.err))
        return None if not all(r.ok for r in reps) else reps

    def disputed(self, task: dict, walk: dict):
        stop = walk.get("raw") or {}
        P = self._at([*task["path"][: walk["reached"] + 1], walk["pose"]])
        if P is None:
            return "the Python walk does not reach the JS's stop along the same path"
        a, b = np.asarray(walk["pose"], float), np.asarray(task["path"][walk["reached"] + 1], float)
        C, place = self.C, self.C.placement
        if walk["reached"] + 1 >= len(task["path"]):
            return f"the JS walked the whole path but ended {walk['pose']}, not at the task's pose"
        base = None  # a joint stop: the tables decide
        if stop.get("type") in ("clearance", "collision"):
            ids = [C.names.index(x) if x in C.names else -1 for x in (stop["a"], stop["b"])]
            pair = next((n for n, p in enumerate(C.pairs) if {p[0], p[1]} == set(ids)), None)
            if pair is None:
                return f"the JS stop names a pair {stop['a']} × {stop['b']} the Python collider does not test"
            i, k = C.pairs[pair][:2]
            base = 0.0 if C.pairs[pair][2] == "self" else CLEAR
        elif stop.get("type") != "joint":
            return f"the JS stop {stop} is not one the oracle checks"
        worst = np.inf
        for u in np.linspace(0, 1, POINTS):
            if not P.solve(a + u * (b - a)).ok:
                return f"the segment leaves the IK at u {u:.3f}"
            reps = self._ball(P)
            if reps is None:
                return f"the error ball leaves the IK at u {u:.3f}"
            for r in reps:
                st = place.pose_state(r)
                if stop.get("type") == "joint":
                    if self.limits.violations(st.leg_q, partners=self.space.partners):
                        return f"a pose of the ball at u {u:.3f} is past the joint tables"
                    continue
                R, t = C.placed(st)
                tf = C._transforms(R, t, np.array([pair]))
                worst = min(worst, C.distance(i, k, tf)[0])
        if base is not None and worst < base:
            return f"{stop['a']} × {stop['b']} come within {worst:.3f} mm (base {base}) in the ball"
        return None

    def final(self, task: dict):
        P = self._at(task["path"])
        if P is None:
            return "the Python walk does not reach the task's pose along its own path"
        place = self.C.placement
        reps = P.solve_many(extremes(P.last(), P.center, self.err))
        if not all(r.ok for r in reps):
            return "an extreme of the error ball at the final pose leaves the IK"
        for n, r in enumerate([P.solve(P.last()), *reps]):
            rep = self.C.check(place.pose_state(r), CLEAR, self.limits)
            if rep["collisions"] or rep["near"]:
                x = (rep["collisions"] or rep["near"])[0]
                return f"{'the pose' if n == 0 else f'extreme {n - 1}'}: {x.get('a', x)} × {x.get('b', '')} {x.get('d', '')}"
        return None
