"""The machine's motion space for the host (host/safety/guard.py), the plant and
the tests: space/ in this process (exact-mesh collision on the compiled triangle trees, the IK
and joint tables, the operational error ball), a platform per Space.

One engine per process holds the scene, the collider and the joint tables
(built on first use, ~3 s; a Space made after the assets it was built from
changed — `npm run space` since — gets a new one; an existing Space keeps
its engine: callers compare signatures); each Space is a platform of
its own on it, starting at zero (pose 0) and carrying its IK branch, so
every query walks on from where the last one left it, and a lane of the engine (its probe's memory and
scratch: space/space.py lane) and a lock. Queries on one Space are serialized; two Spaces' run at once, on threads of
this process: the kernels hold no GIL (space/nbjit.py), so the stream's wall, a planner's walk and a Go
share the one collider, its trees and its tables (the hub's one copy). The probe's memory only skips work: a verdict is a function of
the pose (or chord) and the operational error alone (space/probe.py; tests/test_space_history.py), so
no query depends on what was asked before, or on which lane asked it.

    s = Space()
    w = s.segment([0, -60, 0, 0, 0, 0])   # Walk(pose≈[0, -43.0, …], u≈0.72, stop={…, 'text': …})

Poses are [x, y, z mm, roll, pitch, yaw deg] relative to zero (pose 0, space/legkin.py; home, the rest pose, is motion_space JSON's).
A stop is the violation that ends a walk (space/stops.py), with
'text', a one-line description (stop_text); None means the target was reached.
"""

from __future__ import annotations

import json

from core.paths import joint_limits_json
import threading
import warnings
from dataclasses import dataclass
from collections.abc import Callable, Iterable
from typing import NotRequired, TypedDict

import numpy as np
from numpy.typing import ArrayLike, NDArray

from space.cleartables import require
from space.collide import CLEAR, Collider
from space.error import ERR
from space.stops import stop_text
from space import limits_load
from space.limits import Limits
from space.scene import ASSETS, load_scene
from space.tracked_platform import Platform
from space.walkbatch import MIN_POSES, Batch, Disagrees
from space.walkcover import Walk as CoverWalk  # `Walk` here is the result of `segment`
from space.scene import clear as clear_scenes
from space.signature import assets_signature
from space.space import FAST, Meshes
from space.space import Space as _Space
from space.space import space_signature

INPUTS = (
    "model.glb",
    "catalog.json",
    "rig.json",
    "joint_limits.json",
    "clearance.npz",
)  # what the engine is built from


class SpaceError(RuntimeError):
    pass


# A violation that ends a walk: the engine's stop dict (its `type` and fields, space/stops.py) plus its one-line `text`.
Stop = dict[str, object]


class Pair(TypedDict):
    """A pair of parts closer than the margin (or in contact): d mm, the meshes' slack at the pair."""

    a: str
    b: str
    d: float
    slack: NotRequired[float | None]  # (the meshes' slack; absent where the pair came from the tables alone)


class Joint(TypedDict):
    """A joint past its swept range: deg past it (joint: its name, e.g. R1), and the pair of parts that stops it there
    (a, b: the joint's stop in the tables)."""

    leg: int
    joint: str
    past: float
    a: NotRequired[str]
    b: NotRequired[str]


class Report(TypedDict):
    """The nominal geometry at a pose that closes (Space.report)."""

    pairs: list[Pair]
    joints: list[Joint]


class Reach(TypedDict):
    """A pose the legs do not close at (Space.report): the legs that cannot reach it."""

    reach: list[int]


class Bound(TypedDict):
    """One end of a feasible interval along an axis (Space.slice): its value and what stops it."""

    value: float
    stop: Stop | None


def _stamp() -> tuple:
    try:
        return tuple((ASSETS / f).stat().st_mtime_ns for f in INPUTS)
    except FileNotFoundError as e:
        raise SpaceError(f"no {e.filename}: npm run assets") from None


def current_signature() -> str:
    """The signature of the space the assets define now (their JSON alone: space/signature.py)."""
    return assets_signature(ASSETS)


class SpaceState:
    """The process's motion space: signature, margin, err (as motion_space JSON's). A cache of the space, not a controller."""

    def __init__(self):
        self.stamp = _stamp()
        clear_scenes()
        scene = load_scene()
        file = json.loads(joint_limits_json().read_text())
        try:
            limits = Limits(limits_load.checked(file), scene.rig, scene.catalog)
            require(scene, CLEAR)
        except ValueError as e:  # stale tables
            raise SpaceError(str(e)) from None
        self.space = _Space(scene.rig, Collider(scene), limits, err=ERR)
        self.signature = space_signature(scene.rig, scene.catalog, file, CLEAR, ERR)
        self.margin, self.err = CLEAR, dict(ERR)
        self.lock = threading.Lock()


_state: SpaceState | None = None
_state_lock = threading.Lock()


def server() -> SpaceState:
    """The process-wide motion space (built on first use, again if its assets changed)."""
    global _state
    with _state_lock:
        if _state is None or _state.stamp != _stamp():
            _state = SpaceState()
        return _state


@dataclass
class Walk:
    pose: NDArray[np.float64]  # the last feasible pose on the line
    u: float  # how far along it, 0..1
    stop: Stop | None  # what ended it there (None: reached)


@dataclass
class PathWalk:
    pose: NDArray[np.float64]  # the last feasible pose on the polyline
    index: int  # on the segment to poses[index]
    u: float  # how far along that segment, 0..1
    stop: Stop | None  # what ended it there (None: the whole polyline)


def _pose(v) -> list[float]:
    v = [float(x) for x in np.ravel(v)]
    if len(v) != 6 or not all(np.isfinite(v)):
        raise ValueError(f"a pose is 6 finite coordinates, got {v}")
    return v


def _stop(s: Stop | None) -> Stop | None:
    return s and {**s, "text": stop_text(s)}


class Space:
    """A platform walking the machine's motion space (starts at zero, pose 0): every
    pose of the operational error's ball (`err`) around a pose must be feasible."""

    def __init__(self, srv: SpaceState | None = None):
        self.srv = srv or server()
        self.sp = self.srv.space.lane()  # this Space's own probe memory and scratch over the engine's one collider: its queries run beside any other Space's
        self.lock = threading.Lock()  # one thread at a time on this Space (its platform and probe)
        self.P: Platform | None = self.sp.platform()
        self.signature, self.margin, self.err = self.srv.signature, self.srv.margin, self.srv.err

    def close(self) -> None:
        """End this platform (idempotent); any later query raises SpaceError."""
        self.P = None

    def _platform(self) -> Platform:
        if self.P is None:
            raise SpaceError("this Space's session is closed")
        return self.P

    def reset(self) -> None:
        """Back to zero (pose 0)."""
        with self.lock:
            self._platform().reset()

    def check(self, pose: ArrayLike, meshes: Meshes = True) -> Stop | None:
        """The stop at `pose` (None: feasible, and the platform moves there).
        meshes: False = the kinematic constraints only; FAST = the meshes by
        their bounds alone (space/project.py: the Stream gate's wall)."""
        pose, P = _pose(pose), self._platform()
        with self.lock:
            return _stop(self.sp.check(P, pose, meshes=meshes)["stop"])

    def first_stop(
        self,
        poses: ArrayLike,
        meshes: Meshes = True,
        start: tuple[NDArray[np.float64], NDArray[np.float64]] | None = None,
        cancelled: Callable[[], bool] = lambda: False,
        progress: Callable[[float], None] | None = None,
    ) -> int | None:
        """The index of the first of `poses` (n×6) `check` stops, asked in order (None: all pass); the platform walks on from pose to pose, and ends
        where that walk leaves it. start: a platform state (space/tracked_platform.py `save`) to begin from, default where this platform is.
        cancelled() is asked before each pose (a block of them, batched): True answers the index reached. progress(fraction) as the walk passes
        poses. A long FAST walk is asked in blocks on threads (space/walkcover.py): its bar is the cover, not this loop's verdict per pose: a
        tick passes if its own e-check passes or a larger certified error ball covers it, so the first refusal is never earlier than this loop's
        and equals it wherever this loop's refusal is not covered by such a ball. The two accepted consequences (user, 2026-12-07): a tick
        whose own e-check fails from loose bounds may pass inside a covering ball, and the 2e and 4e balls are audited (space/climbaudit.py),
        not proven. The loop below answers a short walk, one the batch declines, or one it disagreed on (the walk's exit check)."""
        rows = np.asarray(poses, float)
        with self.lock:
            P = self._platform()
            if start is not None:
                P.restore(start)
            if (
                meshes == FAST
                and rows.ndim == 2
                and rows.shape[1] == 6
                and len(rows) >= MIN_POSES
                and np.isfinite(rows).all()
            ):
                batch = Batch.of(self.sp)
                if batch is not None:
                    s0 = P.save()
                    try:
                        return CoverWalk(self.sp, P, rows, cancelled, progress).run()
                    except Disagrees as e:
                        warnings.warn(
                            f"the batched walk disagreed with check ({e}): walked pose by pose",
                            RuntimeWarning,
                            stacklevel=2,
                        )
                        P.restore(s0)
            for i, pose in enumerate(rows):
                if progress is not None:
                    progress(i / len(rows))
                if cancelled() or self.sp.check(P, _pose(pose), meshes=meshes)["stop"] is not None:
                    return i
        return None

    def report(self, pose: ArrayLike) -> Report | Reach:
        """The nominal geometry at `pose`, feasible or not (no error ball):
        {'pairs': [{a, b, d mm[, slack mm]}] closer than the margin on the meshes (space/collide.py on_meshes at the
        pair's slack; d ≤ 0: in contact, −d
        how deep: space/depth.py — a lower bound, monotone only while shallow:
        a thin part's peaks at half its thickness and then falls, faces crossing
        with no vertex inside read 0; never ratchet it without a bound, as
        host/safety/wayout.py's SEPARATE), 'joints':
        [{leg, joint, past deg}] past their swept range}; or {'reach': legs}
        when it does not close (the platform stays). The platform moves there."""
        pose, P = _pose(pose), self._platform()
        sp = self.sp
        coll, limits = sp.collider, sp.limits
        if coll is None or limits is None:  # SpaceState builds the full space
            raise RuntimeError("the space is not built: no collider or limits")
        with self.lock:
            r = P.solve(pose)  # transactional: on failure P stays
            if not r.ok:
                return {"reach": [i for i, ok in enumerate(r.legs_ok) if not ok]}
            rep = coll.check(st := coll.placement.pose_state(r), margin=sp.margin)  # the meshes, no tables
            joints = limits.violations(r.q, partners=False)
            pairs: list[Pair] = [
                {"a": c["a"], "b": c["b"], "d": -coll.depth(st, c["a"], c["b"]), "slack": c["slack"]}
                for c in rep["collisions"]
            ]
        near: list[Pair] = [{"a": n["a"], "b": n["b"], "d": float(n["d"]), "slack": n["slack"]} for n in rep["near"]]
        pairs += near
        out: Report = {
            "pairs": pairs,
            "joints": [
                {"leg": j["leg"], "joint": j["joint"], "past": abs(j["qDeg"] - j["limitDeg"]), "a": j["a"], "b": j["b"]}
                for j in joints
            ],
        }
        return out

    def segment(self, to: ArrayLike, meshes: Meshes = True) -> Walk:
        """Walk the straight line to `to`; the platform ends at the walk's pose.
        meshes: False = the kinematic constraints only (IK, joint tables);
        FAST = the fast wall's walk (space/project.py)."""
        to, P = _pose(to), self._platform()
        with self.lock:
            r = self.sp.segment(P, to, meshes=meshes)
        return Walk(np.array(r["pose"], float), float(r["u"]), _stop(r["stop"]))

    def certify_path(self, poses, meshes: Meshes = True) -> PathWalk:
        """Walk the polyline through `poses` (n × 6) from the current pose,
        segment by segment, to the first violation (meshes: as segment's); the
        platform ends at the last feasible pose, on its IK branch."""
        rows = np.atleast_2d(np.asarray(poses, float))
        if not len(rows):
            raise ValueError("certify_path: no poses")
        rows, P = [_pose(p) for p in rows], self._platform()
        with self.lock:
            r = self.sp.certify(P, rows, meshes)
        return PathWalk(np.array(r["pose"], float), int(r["index"]), float(r["u"]), _stop(r["stop"]))

    def slice(self, axis: int, sign: int) -> dict[str, Bound]:
        """The feasible interval's end along one axis from the current pose:
        {'kinematic', 'scan', 'certify'} -> {'value', 'stop'} (certify: the
        walk's guarantee, to its resolution: space/space.py)."""
        if axis not in range(6) or sign not in (-1, 1):
            raise ValueError(f"axis 0..5 and sign ±1, got {axis}, {sign}")
        P, out = self._platform(), {}
        with self.lock:
            for y in self.sp.slice(P, axis, sign):
                if "value" in y:
                    out[y["pass"]] = {"value": y["value"], "stop": _stop(y["stop"])}
        return out

    def pose(self) -> NDArray[np.float64]:
        with self.lock:
            return self._platform().last()

    def nominal(self, pose: Iterable[float]) -> bool:
        """`pose` inside the motion space as the machine is, from zero: it closes, every joint and partner range holds, and no two
        parts come closer than the margin (the meshes). No operational error ball: that is `check`'s, for where a command may go."""
        from space.stops import kinematic  # the engine's process only

        sp = self.sp
        if sp.collider is None:  # SpaceState builds the full space
            raise RuntimeError("the space is not built: no collider")
        with self.lock:
            P = self._platform()
            P.reset()
            k = kinematic(P, [float(x) for x in pose], sp.limits, sp.partners, None)
            if k["stop"] is not None:
                return False
            rep = sp.collider.check(sp.collider.placement.pose_state(k["r"]), margin=sp.margin)
            return not rep["collisions"] and not rep["near"]

    def crank_deg(self) -> NDArray[np.float64]:
        """Crank angles (space/legkin.py q[0], deg) at the current pose."""
        with self.lock:
            return np.degrees(self._platform().last_q()[:, 0])


__all__ = ["Space", "SpaceError", "Walk", "PathWalk", "server", "current_signature"]
