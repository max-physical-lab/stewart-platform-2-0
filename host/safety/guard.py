"""The host's geometric safety: where the operator sends the platform is
certified in the motion space before the host goes there.

The motion space is space/'s predicate (space/runtime.py: one engine in this
process, a platform per Space): every leg closes, every joint within its range
(R1 is the mechanical stop: a crank driven past it stalls and trips 0x9D),
no part collision. A query costs 2.3 ms (kinematic) to 36 ms (with the
meshes): fine per operator command, far too slow per 800 Hz tick; so
geometry is certified before execution and timing only chooses when:
- stream: each target is walked from the last certified one on the fast
  mesh wall (space/project.py: the meshes by their bounds alone, every pose
  it passes the mesh test passes; the kinematic tables alone admitted the
  rod 2.7 mm into its motor block, docs/architecture.md); the host streams
  to where the walk stopped, and reports why (`limit`). The walks run off
  the session's thread in the server (host/safety/wallgate.py: 1–20 ms a target), so a
  certified pose comes back a few ms after its target (poll), and every one
  is handed to the host in order, one a poll: the chain the walks certified
  is the host's, each walked from the last. A stream is anchored where the
  host comes to rest (start): a refused start or an ended gate leaves it
  unanchored, the next target starts it anew; a move under the stream holds
  its targets until it ends (host/session/streammode.py). The stream filter's path
  between two certified poses is not a straight line while it turns
  (ASSUMED within the space's margin, motion_space JSON `margin`).
- move: the straight line from the setpoint on the same fast wall, at Go
  (and the way home a Script run or Balance plans first); a move that stops
  short is refused, with how far it gets. One wall decides every commanded
  pose (a stream's walk, a Go, the sliders' ranges): on the mesh test a Go
  reached poses the sliders' bands then called past the wall (fast pass ⇒
  mesh pass, not back). Moves walk a platform of their own: a refusal leaves
  the stream's chain and limit as they were.
- a way out: a platform resting outside the space (a cold machine on its R1
  stops, a released one collapsed onto its parts) can only move by leaving
  what it rests on (host/safety/wayout.py): the line to the target (in the space) is
  sampled from the setpoint on the nominal geometry until a sample is in the
  space with the error ball too; where that line presses it harder, down what
  it rests on first (host/safety/escape.py); toward the space's home (`refuge`) if
  neither leaves it toward the target (from the cold stops, a yawed target
  drives three legs back onto R1). Up to there only the nominal geometry must
  improve: inside the error band, a deeper error-ball violation is not
  ratcheted. From there on it is routed to the target as any move, on the
  meshes (host/safety/escape.py route), its waypoints driven at rest at each
  (host/rules/plan.py plan_path). A way out costs seconds (10–16 s on felix from its
  deploy's collapse), so the live session walks it off its thread while the
  host holds (host/safety/certify.py; `outside` tells it is one; `cancelled` stops it
  between samples, `progress` hears each stage).
  Outside is outside the fast wall: a rest Enable holds where the platform
  fell (host/session/host.py) is outside it or not, whatever the mesh test says.
  A stream does not start outside the space: entering Stream there takes the
  way out only into it (`enter`: to its first sample in the space, no route:
  a stream needs only to be inside; a sag past a stream's limit moves one
  sample), its targets waiting until it is in (host/session/streammode.py). In is inside
  the fast wall too, where a stream may start (in on the meshes alone it
  was refused there).
Scripts are certified once (host/session/scenarios.py walked through the machine's
space about home in tests/test_space_assets.py);
the balancer's tilt stays inside its cap (control/balancer.py).
The space must be the one the plant's MJCF was built for (signature).
"""

from __future__ import annotations

import json
import math
from collections import deque
from collections.abc import Callable
from typing import TypedDict, TypeIs

import numpy as np
from numpy.typing import ArrayLike, NDArray

from core.rig import rig_of
from kin.crank import CrankIK
from space.scene import ASSETS
from space.space import FAST
from space.runtime import Space, SpaceState, server

from .crankway import by_cranks
from .escape import descend, route
from .wallgate import Reply, WallGate
from .wayout import WAY_STEP, Exit

_WARM: set[str] = set()  # what this process has compiled of the space's queries (Safety._warm)


class _Home(TypedDict):
    pose: list[float]


class _Band(TypedDict):  # an axis's or a crank's range (deg, mm)
    min: float
    max: float


class _Motion(
    TypedDict
):  # the keys of motion_space JSON (generated in web/assets/) the guard reads (space/ certifies the file)
    home: _Home
    extents: list[_Band]
    crank: list[_Band]


def _quiet(stage: str, fraction: float) -> None:
    """A progress hearer that hears nothing."""


def _is_ranges(reply: object) -> TypeIs[dict[str, object]]:
    return isinstance(reply, dict)


def _ranges_reply(reply: object) -> dict[str, object]:
    if not _is_ranges(reply):  # the wall's ranges reply (wallgate.Work.ranges)
        raise TypeError(f"a ranges reply is a dict, not {type(reply).__name__}")
    return reply


def wire_of(msg: Reply) -> dict[str, object]:
    """One of the wall's replies (host/safety/wallgate.py: ("ranges", page, reply) | ("error", what, text, …)) as the wire says it."""
    if msg[0] == "ranges":
        return {"type": "ranges", "to": msg[1], **_ranges_reply(msg[2])}
    if msg[0] == "error":
        return {"type": "error", "message": f"the wall ({msg[1]}): {msg[2]}"}
    raise ValueError(f"no wire form for the wall's {msg[0]!r} reply")


class Safety:
    def __init__(
        self, signature: str | None = None, srv: SpaceState | None = None, walks: bool = False, background: bool = False
    ) -> None:
        """`srv`: the engine (space/runtime.py; default this process's); `walks`: this one walks ways out
        (the certify planner's: host/safety/certify.py), warmed for them; `background`: the stream's walks and
        slider ranges on a thread of their own (the server's). The stream's platform is the wall's
        (host/safety/wallgate.py), not one here."""
        self.srv: SpaceState = srv or server()
        if signature is not None and self.srv.signature != signature:
            raise RuntimeError(f"motion space {self.srv.signature} is not the plant's {signature}: npm run space")
        self.mover = Space(self.srv)  # moves are certified on this one
        self.ik: CrankIK | None = None  # the way out by the cranks' kinematics (built on its first use)
        self.cursor: NDArray[np.float64] = np.zeros(6)  # the last certified stream pose handed on
        self.limit: str | None = None  # why the last stream target was cut short
        self.anchored = False  # a stream started (start) and not ended since: its targets walk on
        self.chain: deque[Reply] = deque()  # certified stream poses back from the gate, not yet handed on
        self.wall = WallGate(
            background, signature
        )  # the stream's walks and the slider ranges (host/safety/wallgate.py)
        self.replies: list[Reply] = []  # the gate's other replies since the last poll (ranges, errors)
        space: _Motion = json.loads((ASSETS / "motion_space.json").read_text())
        self.refuge = np.array(space["home"]["pose"], float)
        self.crank: list[_Band] | None = space.get(
            "crank"
        )  # each crank's range in deg (hello.crank: the timeline's bands), from the same file as the extent
        self.extent: list[list[float]] = [
            [e["min"] for e in space["extents"]],
            [e["max"] for e in space["extents"]],
        ]  # per axis, certified
        self._warm(walks)

    def _warm(self, walks: bool) -> None:
        """Once a process: every query a move makes (and a way out's walk: `walks`, the worker
        that walks them, host/safety/certify.py), asked once. The space's kernels
        are numba, compiled on first use and cached beside the code: a fresh checkout (a deploy,
        felix-serve) compiled them in its first way out, measured on felix 7.9 s of it on the
        session thread (its frames frozen) and ~13 s more before the walk's first sample.
        Here they compile where the session is built (the server's prewarm, off its thread)."""
        m, low = self.mover, self.refuge - [0, 0, 50, 0, 0, 0]  # below the space: a rest on the stops
        if "moves" not in _WARM:
            for at in (self.refuge, low):
                for meshes in (True, FAST):  # FAST: in or outside (start, outside), the mesh test: a way out's end
                    m.reset()
                    m.check(at, meshes)
            for meshes in (True, False, FAST):  # FAST: a Go, True: a way out's route
                m.reset()
                m.check(self.refuge)
                m.segment(self.refuge + [1, 0, 0, 0, 0, 1], meshes=meshes)
            _WARM.add("moves")
        if walks and "walks" not in _WARM:
            for at in (self.refuge, low):
                m.reset()
                m.report(at)
            _WARM.add("walks")
        m.reset()

    def close(self) -> None:
        """End its platform and the wall's process (the engine is the process's: it stays)."""
        self.mover.close()
        self.wall.close()

    def start(self, pose: ArrayLike) -> None:
        """A stream starts where the host comes to rest (`pose`), which must be inside
        the wall its walks keep to (ValueError: outside, a move takes the way out;
        one fast check here, ~5 ms, once per stream)."""
        self.leave()
        m = self.mover  # checked on the movers' platform: a refusal leaves the stream's where it was
        m.reset()
        stop = m.check(pose, FAST)
        if stop is not None:
            raise ValueError(f"the platform is outside the motion space ({stop['text']}): Move it back in first")
        self.wall.start(pose)
        self.cursor, self.anchored = np.asarray(pose, float).copy(), True

    def leave(self) -> None:
        """The stream is over (another mode, a new start): its poses still on the way are dropped."""
        self.wall.leave()
        self.anchored, self.limit = False, None
        self.chain.clear()

    def send(self, target: ArrayLike) -> None:
        """Walk toward `target` (host/safety/wallgate.py): its certified poses come back to `poll`, in order. ValueError: no start."""
        if not self.anchored:
            raise ValueError("the stream has no start: start it where the host rests")
        self.wall.stream(np.asarray(target, float))

    def stream(self, target: ArrayLike) -> NDArray[np.float64] | None:
        """`send`, then `poll`: the next certified pose to hand on (the target if reachable, else where the walk stopped); None if
        none is back yet."""
        self.send(target)
        return self.poll()

    def poll(self) -> NDArray[np.float64] | None:
        """The oldest certified stream pose back and not handed on (cursor and limit
        with it), None if none; the gate's other replies go to `replies`. A refused
        start or a dead gate ends the stream (unanchored: the next target restarts it)."""
        for msg in self.wall.poll():
            if msg[0] == "streamed":
                self.chain.append(msg)
                continue
            if msg[0] == "error" and (
                msg[1] == "gate" or msg[1] in ("start", "stream") and msg[3:4] in ((), (self.wall.gen,))
            ):
                self.leave()  # this stream's start refused, a walk of it failed, or the gate gone
            self.replies.append(msg)
        if not self.chain:
            return None
        got = self.chain.popleft()
        limit = got[3]
        self.cursor = np.array(got[2], float)
        self.limit = limit if isinstance(limit, str) else None  # the walk's why: a str, or None (it reaches)
        return self.cursor.copy()

    def drain(self) -> list[dict[str, object]]:
        """The gate's replies since the last poll, as the wire says them (`ranges` to the page that asked, `error` to every page):
        the one decoding of the wall's tuples (host/served/realwall.py)."""
        out = [wire_of(m) for m in self.replies]
        self.replies.clear()
        return out

    @property
    def walking(self) -> bool:
        """The stream's latest target not walked and handed on yet (the frame's `walking`)."""
        return self.wall.walking or bool(self.chain)

    def outside(self, start: ArrayLike) -> bool:
        """Resting outside the space: a move from `start` is a way out (seconds: host/safety/certify.py)."""
        self.mover.reset()
        return self.mover.check(start, FAST) is not None

    def move(
        self,
        start: ArrayLike,
        target: ArrayLike,
        cancelled: Callable[[], bool] = lambda: False,
        progress: Callable[[str, float], None] | None = None,
        enter: bool = False,
    ) -> list[NDArray[np.float64]]:
        """The certified waypoints [start, …, target] of a move (ValueError: refused): in the
        space, the straight line; from a rest outside it, its way out (`cancelled()` stops it
        between samples; `progress(stage, fraction)` hears how far each stage is; `enter`: only
        into the space, [start, …, the first point in it])."""
        m = self.mover
        m.reset()  # its verdict is the pose's alone, whatever was asked before (space/runtime.py)
        if m.check(start, FAST) is not None:  # resting outside the space: on its stops, collapsed onto its parts
            points = self._way_out(start, target, cancelled, progress or _quiet, enter)
            self.limit = None
            return points
        w = m.segment(target, meshes=FAST)
        if w.stop is not None:
            end = ", ".join(f"{x:.1f}" for x in w.pose)
            raise ValueError(
                f"the move leaves the motion space at {100 * w.u:.0f} % ({w.stop['text']}); it gets as far as [{end}]"
            )
        self.limit = None
        return [np.asarray(start, float), np.asarray(target, float)]

    def _way_out(
        self,
        start: ArrayLike,
        target: ArrayLike,
        cancelled: Callable[[], bool],
        progress: Callable[[str, float], None],
        enter: bool = False,
    ) -> list[NDArray[np.float64]]:
        """A move from outside the space that only leaves what it rests on (ValueError if none):
        the straight line, else down the deficits first (host/safety/escape.py); from where it is in
        the space, routed to the target (`enter`: it ends there). When none of those leaves, the
        cranks turned together toward the target's angles (host/safety/crankway.py) until a route
        from where they are is certified."""
        m = self.mover
        stop = m.check(target, FAST)
        if stop is not None:
            raise ValueError(f"the target is outside the motion space ({stop['text']})")
        try:
            return self._pose_way_out(start, target, cancelled, progress, enter)
        except ValueError as pose_way:
            if cancelled():
                raise

            def rest(c: NDArray[np.float64]) -> list[NDArray[np.float64]]:
                return [] if enter else route(m, c, target, progress, via=self.refuge, cancelled=cancelled)

            try:
                if self.ik is None:
                    self.ik = CrankIK(rig_of())
                return by_cranks(m, self.ik, start, target, m.margin, cancelled, progress, rest)
            except ValueError as cranks:
                raise ValueError(f"{pose_way}; by the cranks: {cranks}") from None

    def _pose_way_out(
        self,
        start: ArrayLike,
        target: ArrayLike,
        cancelled: Callable[[], bool],
        progress: Callable[[str, float], None],
        enter: bool,
    ) -> list[NDArray[np.float64]]:
        """The pose-space ways out: the straight line or down the deficits, then the in-space route."""
        m = self.mover
        tried: list[str] = []
        for aim in self._aims(start, target):
            try:
                points, c = self._out(start, aim, cancelled, progress)
                break
            except ValueError as e:
                if cancelled():
                    raise
                tried.append(
                    f"{'to the target' if aim is target else 'to home' if aim is self.refuge else 'untwisted in place'}: {e}"
                )
        else:
            raise ValueError(
                "the platform rests outside the motion space and no way out leaves it: " + "; ".join(tried)
            )
        if enter:
            return points + [np.asarray(c, float)]
        rest = route(m, c, target, progress, via=self.refuge, cancelled=cancelled)
        return points + ([] if len(rest) == 1 else [c, *rest[:-1]]) + [np.asarray(target, float)]

    def _aims(self, start: ArrayLike, target: ArrayLike) -> list[NDArray[np.float64]]:
        """What a way out heads for: the target, home, and the rest untwisted in place (its three angles to zero at its
        own x, y, z: the collapsed side raised, the other lowered). A rest the space refuses as ill-conditioned (a
        collapse near a type-2 singularity) untwists first. Measured from 2026-12-01's rest (σ_min 0.306, tilt 29°,
        yaw −44°): untwisting in place raised σ_min to 0.548 over its first tenth and entered the space at 6 % of the way,
        the crank line or the straight line home to ~0.45 and 10 %; levelling roll and pitch alone, the yaw kept,
        closed L0 × L1's rod yokes at once (scratch study, the 12-01 incident record)."""
        a, t = np.asarray(start, float), np.asarray(target, float)
        untwist = np.r_[a[:3], 0.0, 0.0, 0.0]
        aims = [t] + ([self.refuge] if not np.allclose(t, self.refuge) else [])
        if any(np.allclose(untwist, x) for x in aims) or np.abs(a[3:]).max() < 1.0:
            return aims
        self.mover.reset()
        stop = self.mover.check(a, FAST)
        self.mover.reset()
        return [untwist, *aims] if stop is not None and stop.get("type") == "condition" else [*aims, untwist]

    def _out(
        self, start: ArrayLike, aim: ArrayLike, cancelled: Callable[[], bool], progress: Callable[[str, float], None]
    ) -> tuple[list[NDArray[np.float64]], NDArray[np.float64]]:
        """(waypoints from start, c in the space): the straight line toward `aim`, else down first."""
        try:
            return self._straight_out(start, aim, cancelled, progress)
        except ValueError as straight:
            if cancelled():
                raise
            try:
                return descend(self.mover, start, aim, self.mover.margin, cancelled, progress)
            except ValueError as down:
                raise ValueError(f"the straight line: {straight}; down what it rests on: {down}") from None

    def _straight_out(
        self, start: ArrayLike, target: ArrayLike, cancelled: Callable[[], bool], progress: Callable[[str, float], None]
    ) -> tuple[list[NDArray[np.float64]], NDArray[np.float64]]:
        """([start], c): the straight line's samples fed to the rule until c is in the space."""
        m = self.mover
        a = np.asarray(start, float)
        d = np.asarray(target, float) - a
        n = max(1, math.ceil(max(np.abs(d[:3]).max() / WAY_STEP[0], np.abs(d[3:]).max() / WAY_STEP[1])))
        m.reset()
        rule = Exit(m.margin)
        for k in range(n + 1):
            if cancelled():
                raise ValueError(f"the way out was cancelled at {100 * k / n:.0f} %")
            x, at = a + d * k / n, f"{100 * k / n:.0f} %"
            progress("the straight line", k / n)
            rep = m.report(x)
            if "reach" in rep:
                raise ValueError(f"it leaves the legs' reach (leg {rep['reach']}) at {at}")
            why = rule.feed(rep)
            if why:
                raise ValueError(f"{why} at {at}")
            if rule.clear and m.check(x, FAST) is None:  # in the space (the fast wall's), the error ball too
                return [a], x
        raise ValueError("it never enters the motion space")  # the target is in it: not reached
