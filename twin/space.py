"""The machine's motion space for the host (host/safety.py), the plant and
the tests: space/ in this process (exact-mesh collision on coal, the IK
and joint tables, the operational error ball), a platform per Space.

One engine per process holds the scene, the collider and the joint tables
(built on first use, ~3 s; a Space made after the assets it was built from
changed — `npm run space` since — gets a new one; an existing Space keeps
its engine: host/live.py compares signatures); each Space is a platform of
its own on it, starting at zero (pose 0) and carrying its IK branch, so
every query walks on from where the last one left it. Queries on one engine
are serialized. Its probe's memory is shared by every Space on it and only
skips work: a verdict is a function of the pose (or chord) and the
operational error alone (space/probe.py; tests/test_space_history.py), so
no query depends on what was asked before. Parallel walks take a process
each (balance/envelope.py): coal holds the GIL.

    s = Space()
    w = s.segment([0, -60, 0, 0, 0, 0])   # Walk(pose≈[0, -43.0, …], u≈0.72, stop={…, 'text': …})

Poses are [x, y, z mm, roll, pitch, yaw deg] relative to zero (pose 0, web/kin; home, the rest pose, is motion_space.json's).
A stop is the violation that ends a walk (space/kinematic.py), with
'text', a one-line description (stop_text); None means the target was reached.
"""

from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass

import numpy as np

from space.cleartables import require
from space.collide import CLEAR, Collider
from space.error import ERR
from space.kinematic import stop_text
from space.limits import Limits
from space.scene import ASSETS, load_scene
from space.scene import clear as clear_scenes
from space.signature import assets_signature
from space.space import Meshes
from space.space import Space as _Space
from space.space import space_signature

INPUTS = ("model.glb", "catalog.json", "rig.json", "joint_limits.json", "clearance.npz")  # what the engine is built from


class SpaceError(RuntimeError):
    pass


def _stamp() -> tuple:
    try:
        return tuple((ASSETS / f).stat().st_mtime_ns for f in INPUTS)
    except FileNotFoundError as e:
        raise SpaceError(f"no {e.filename}: npm run assets") from None


def current_signature() -> str:
    """The signature of the space the assets define now (their JSON alone: space/signature.py)."""
    return assets_signature(ASSETS)


class Engine:
    """The process's motion space: signature, margin, err (as motion_space.json's)."""

    def __init__(self):
        self.stamp = _stamp()
        clear_scenes()
        scene = load_scene()
        file = json.loads((ASSETS / "joint_limits.json").read_text())
        try:
            limits = Limits(file, scene.rig, scene.catalog)
            require(scene, CLEAR)
        except ValueError as e:  # stale tables
            raise SpaceError(str(e)) from None
        if os.environ.get("SP2_WHATIF"):  # a geometry what-if (design/clampwhat.py variant): never the machine's verdicts
            from design.clampwhat import build  # noqa: PLC0415
            self.space = build(os.environ["SP2_WHATIF"])[0]
        else:
            self.space = _Space(scene.rig, Collider(scene), limits, err=ERR)
        self.signature = space_signature(scene.rig, scene.catalog, file, CLEAR, ERR)
        self.margin, self.err = CLEAR, dict(ERR)
        self.lock = threading.Lock()


_engine: Engine | None = None
_engine_lock = threading.Lock()


def server() -> Engine:
    """The process-wide engine (built on first use, again if its assets changed)."""
    global _engine
    with _engine_lock:
        if _engine is None or _engine.stamp != _stamp():
            _engine = Engine()
        return _engine


@dataclass
class Walk:
    pose: np.ndarray  # the last feasible pose on the line
    u: float  # how far along it, 0..1
    stop: dict | None  # what ended it there (None: reached)


@dataclass
class PathWalk:
    pose: np.ndarray  # the last feasible pose on the polyline
    index: int  # on the segment to poses[index]
    u: float  # how far along that segment, 0..1
    stop: dict | None  # what ended it there (None: the whole polyline)


def _pose(v) -> list[float]:
    v = [float(x) for x in np.ravel(v)]
    if len(v) != 6 or not all(np.isfinite(v)):
        raise ValueError(f"a pose is 6 finite coordinates, got {v}")
    return v


def _stop(s):
    return s and {**s, "text": stop_text(s)}


class Space:
    """A platform walking the machine's motion space (starts at zero, pose 0): every
    pose of the operational error's ball (`err`) around a pose must be feasible."""

    def __init__(self, srv: Engine | None = None):
        self.srv = srv or server()
        self.P = self.srv.space.platform()
        self.signature, self.margin, self.err = self.srv.signature, self.srv.margin, self.srv.err

    def close(self) -> None:
        """End this platform (idempotent); any later query raises SpaceError."""
        self.P = None

    def _platform(self):
        if self.P is None:
            raise SpaceError("this Space's session is closed")
        return self.P

    def reset(self) -> None:
        """Back to zero (pose 0)."""
        with self.srv.lock:
            self._platform().reset()

    def check(self, pose, meshes: Meshes = True) -> dict | None:
        """The stop at `pose` (None: feasible, and the platform moves there).
        meshes: False = the kinematic constraints only; FAST = the meshes by
        their bounds alone (space/project.py: the Stream gate's wall)."""
        pose, P = _pose(pose), self._platform()
        with self.srv.lock:
            return _stop(self.srv.space.check(P, pose, meshes=meshes)["stop"])

    def report(self, pose) -> dict:
        """The nominal geometry at `pose`, feasible or not (no error ball):
        {'pairs': [{a, b, d mm[, slack mm]}] closer than the margin on the meshes (space/collide.py on_meshes at the
        pair's slack; d ≤ 0: in contact, −d
        how deep: space/depth.py — a lower bound, monotone only while shallow:
        a thin part's peaks at half its thickness and then falls, faces crossing
        with no vertex inside read 0; never ratchet it without a bound, as
        host/wayout.py's SEPARATE), 'joints':
        [{leg, joint, past deg}] past their swept range}; or {'reach': legs}
        when it does not close (the platform stays). The platform moves there."""
        pose, P = _pose(pose), self._platform()
        sp = self.srv.space
        coll, limits = sp.collider, sp.limits
        assert coll is not None and limits is not None  # Engine builds the full space
        with self.srv.lock:
            r = P.solve(pose)  # transactional: on failure P stays
            if not r.ok:
                return {"reach": [i for i, ok in enumerate(r.legs_ok) if not ok]}
            rep = coll.check(st := coll.placement.pose_state(r), margin=sp.margin)  # the meshes, no tables
            joints = limits.violations(r.q, partners=False)
            pairs = [{"a": c["a"], "b": c["b"], "d": -coll.depth(st, c["a"], c["b"]), "slack": c["slack"]}
                     for c in rep["collisions"]]
        pairs += [{"a": n["a"], "b": n["b"], "d": float(n["d"]), "slack": n["slack"]} for n in rep["near"]]
        return {"pairs": pairs, "joints": [{"leg": j["leg"], "joint": j["joint"], "past": abs(j["qDeg"] - j["limitDeg"])}
                                           for j in joints]}

    def segment(self, to, meshes: Meshes = True) -> Walk:
        """Walk the straight line to `to`; the platform ends at the walk's pose.
        meshes: False = the kinematic constraints only (IK, joint tables);
        FAST = the fast wall's walk (space/project.py)."""
        to, P = _pose(to), self._platform()
        with self.srv.lock:
            r = self.srv.space.segment(P, to, meshes=meshes)
        return Walk(np.array(r["pose"], float), float(r["u"]), _stop(r["stop"]))

    def certify_path(self, poses, meshes: Meshes = True) -> PathWalk:
        """Walk the polyline through `poses` (n × 6) from the current pose,
        segment by segment, to the first violation (meshes: as segment's); the
        platform ends at the last feasible pose, on its IK branch."""
        rows = np.atleast_2d(np.asarray(poses, float))
        if not len(rows):
            raise ValueError("certify_path: no poses")
        rows, P = [_pose(p) for p in rows], self._platform()
        with self.srv.lock:
            r = self.srv.space.certify(P, rows, meshes)
        return PathWalk(np.array(r["pose"], float), int(r["index"]), float(r["u"]), _stop(r["stop"]))

    def slice(self, axis: int, sign: int) -> dict:
        """The feasible interval's end along one axis from the current pose:
        {'kinematic', 'scan', 'certify'} -> {'value', 'stop'} (certify: the
        walk's guarantee, to its resolution: space/space.py)."""
        if axis not in range(6) or sign not in (-1, 1):
            raise ValueError(f"axis 0..5 and sign ±1, got {axis}, {sign}")
        P, out = self._platform(), {}
        with self.srv.lock:
            for y in self.srv.space.slice(P, axis, sign):
                if "value" in y:
                    out[y["pass"]] = {"value": y["value"], "stop": _stop(y["stop"])}
        return out

    def pose(self) -> np.ndarray:
        with self.srv.lock:
            return self._platform().last()

    def crank_deg(self) -> np.ndarray:
        """Crank angles (web/kin q[0], deg) at the current pose."""
        with self.srv.lock:
            return np.degrees(self._platform().last_q()[:, 0])


__all__ = ["Space", "SpaceError", "Walk", "PathWalk", "server", "current_signature"]
