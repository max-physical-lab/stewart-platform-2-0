"""Balance: the host keeps a ball on the plate (camera -> filter -> balancer).

Each tick the estimator (control/estimator.py) is advanced to now with the
input it believed held since the last tick, the policy (control/balancer.py
Balancer, or any (t, estimate) -> pose) picks the next pose from the
estimate, and the estimator learns what that pose will do to the ball.
Frames update the estimator whenever they reach the host: the ball's pixel
read back onto the plate through the host's belief of the plate pose at the
exposure (host/session/host.py belief; hw/camera.py backproject). Where no tick
of the daemon tells that pose (host.unposed counts the frames) it is worked out,
and the filter is told how far off the reading may be for it (`_read`): the more
the plate was asked to move since the last tick, the less such a frame counts.
Before the first tick the frame is not read: the ball is then as unseen as if the
camera had missed it.

The input model: the ball's acceleration on a plate at the pose the host
expects the platform to have, the setpoint through a first-order lag `lag`
(s; 0: the setpoint itself). The policy sees only the estimate. A ball no
frame has seen for LOST s is forgotten (taken away, fallen off, hidden):
the filter starts over at the next sighting. Once told to level off the policy
gets no more estimates, even if the ball comes back. A sighting that is not the
ball on the plate (in the air, not where it can have got to: control/ballgate.py)
is kept (the camera saw it) but not read onto the plate. A still outline that may
be a ball of another size gets the plate moved under it once (ballgate.Nudge).

A plate with no ball to balance rests at the tilt its last ball showed to be level (the
filter's `level`), at the base before any ball. The base itself is not level to the ball:
on REAL a balancing plate stood 0.7 to 1.8 deg off it on average (10 tapes, 2026-12-24),
and a slow tennis ball rolls on from about 1 deg.

It ends (`end`: a trial's time is up, its page has left) with the ball at rest on the plate it
is left on: a plate let go under a rolling ball rolls it off (#1923). The law first takes the
ball to the centre and rests it at the filter's level, once the ball has lain still there. A
ball that rolls easily (golf, ping-pong: from about 4 mm/s², 0.04 deg) may roll on such a plate
anyway: its level is then only known to the pull of the places it has lain, and its rest in one
place shows that pull exactly, the level included in a smooth ball. A ball that rolls on the
level plate is taken back and rested at the tilt that held it still where it lay instead (up to
4 deg off level for a rough ball: the next ball put on such a plate rolls until the law catches
it). Past END_S the plate rests at what it has and `rolling` says whether the ball is still
rolling there; the trial's answer then says so instead of ok (host/served/realhold.py).
"""

from __future__ import annotations

from dataclasses import replace
import math
from typing import Callable

import numpy as np

from hw.camera import Camera
from host.base.policyhooks import Goals, Rests, StateFeedback, Targets
from control.ballgate import BallGate, BallSize, Nudge
from control.balltests import CENTRE, REST_MM, REST_S
from control.estimator import BallKF, KFSpec, ball_accel
from control.loopmargin import LoopMargin, loop_margin
from host.session import heard
from host.session.ballplay import Play
from host.session.modectx import KF
from kin.tilt import TiltCone

Policy = Callable[[float, dict], np.ndarray]  # (t, estimate) -> pose [mm, deg]


LOST = 0.5  # s without a sighting
LEVEL_TOL = 0.02  # mm and deg: an ending Balance this close to its base is at rest (a policy that cannot say so itself)
END_S = 5.0  # s an ending Balance goes on for the ball to come to rest (from the rail it is home in 2.3 s, REAL 12-24)
SETTLE_V = 3.0  # mm/s: at rest on the plate it is left on (faster than this, it is rolling there)
BREAK_MM = 10.0  # mm: having moved this far from where it lay under that plate, the plate does not hold it there
PULL_S = 2.0  # s a ball must lie still before its pull is taken: that pull is shown only there, and the filter's mean of it is still ~10 mm/s² off after 0.5 s, more than a smooth ball's breakaway


def _told(host, t: float) -> np.ndarray:
    """The setpoint in force at t, as far as the host knows (host/session/heard.py `at`). On the served machine `host.setpoint` is the telemetry's, up to 20 ms
    older than the last tick; it is what is left while no tick has a time."""
    at = heard.at(host.ticks, host.asked, t, 1 / host.rate) if host.ticks else None
    return host.setpoint if at is None else at[0]


class Balance:
    label = "balance"  # the session mode it is (host/contract/modereg.py)
    ending = levelling = levelled = False  # `end` was called; the plate goes to rest; it is there
    level_reason: str | None = None
    put_down = False  # its ball is left to the plate at `lean` (`_end_rest`)
    rolling = False  # the plate went to rest (at END_S) with the ball still rolling on it (`_end_rest`)
    left = False  # it ends because its page left, not because its time was up (host/served/realhold.py)

    def __init__(
        self,
        policy: Policy,
        k: float,
        radius_mm: float,
        camera: Camera,
        kf: KFSpec = KF,
        lag: float = 0.0,
        log: bool = True,
        base=None,
        approach=None,
        level=None,
        cone: TiltCone | None = None,
    ):
        """`base`: the pose it balances about (the live machine: home); `approach`
        (plan, t0): a planned move there first (host/rules/plan.py), from host time t0; `level`: the offset in `base` that cancels the base's
        lean against gravity, taken off the input model (a pose at `base` pushes the ball nowhere); `cone`: the certified cone its poses are
        placed in (`base` is in it), which the daemon follows it in (host/served/orders.py ready); None: a policy's offsets are added to `base` as they are."""
        self.policy = policy
        self.k = k
        self.radius = radius_mm
        self.cam = camera
        self.lag = lag
        self.log = log
        self.base = np.zeros(6) if base is None else np.asarray(base, float)
        self.approach = approach
        self.level = np.zeros(6) if level is None else np.asarray(level, float)
        self.cone = cone
        self.est = BallKF(k, kf)
        self.gate, self.size, self.nudge = BallGate(), BallSize(radius_mm), Nudge()
        self.expected = np.zeros(6)  # pose the host expects (lagged setpoint)
        self.last = None
        self.frames = []  # every frame that reached the host, with its reading (if log)
        self.ball: tuple[float, np.ndarray] | None = (
            None  # the last sighting the gate took: (exposure s, [x, y] mm on the plate)
        )
        self.seen = None  # the last of them
        self.read_mm: float | None = None  # the ball radius the last one taken was read with
        # a trial's meter: each frame, as (exposure s, where the ball was; None: the gate did not take it, where it was to be, whether one was read)
        self.on_sight: Callable[[float, np.ndarray | None, np.ndarray, bool], None] | None = None
        self.on_pose: Callable[[float, np.ndarray], None] | None = None  # and each pose asked, (host s, the pose)
        self.play: Play | None = None  # a ball test's program, played by the ticks
        self.end_by: float | None = None  # host s the plate goes to rest at the latest, once ending
        self.still = 0.0  # host s since when it could have been taken for still by the centre
        self.rest: np.ndarray | None = None  # mm/s², the level an ending Balance rests its ball at (None: feedback)
        self.rest_pos: np.ndarray | None = None  # mm, where the ball lay when `rest` was taken
        self.rest_still = 0.0  # host s since when it lay still on `rest`
        self.tried = False  # the filter's level was rested at and did not hold the ball: rest at its pull instead
        # mm/s², the ball's acceleration on a plate at `base`: the tilt against it is where the plate rests without a ball to balance
        self.lean = np.zeros(2)

    def end(self) -> None:
        """The balancing is over: the ball is put down (the module docstring), then the plate goes to rest at the law's `level` rate (then
        `levelled`). No order of a test is played any more and no frame is scored. Called again: nothing."""
        if self.ending:
            return
        self.ending, self.on_sight, self.on_pose, self.play = True, None, None, None
        if isinstance(self.policy, Targets):
            self.policy.set_target(CENTRE)

    def level_off(self, why: str) -> None:
        """End feedback and rest at the estimated level. The first reason stays through the Hold."""
        if self.level_reason is not None:
            return
        self.end()
        self.level_reason = why
        state = self.est.state()
        level = state["level"] / (1 + state["gain"]) if state["ok"] else state["level"]
        self.levelled = False
        self.lean = level
        self.levelling = self.put_down = True

    def _end_rest(self, t: float, est: dict) -> np.ndarray | None:
        """The level an ending Balance rests its ball at from t, or None while feedback still brings the ball there.

        The filter's level is rested at first (`tried`); a ball that rolls on such a plate is taken back by
        feedback and rested at the tilt that held it still where it lay (`pull` then): a ball at rest shows
        that pull exactly, and in a smooth ball the pull is the level. Either is rested at (`levelling`) only
        once the ball has lain still on it for REST_S. Past `end_by` the plate rests at what it has and
        `rolling` says whether the ball is still rolling there. No ball seen, or a policy that cannot say
        when its plate rests (not `Rests`): rested at the filter's level at once."""
        if self.end_by is None:
            self.end_by, self.still = t + END_S, t
        if not est["ok"] or not isinstance(self.policy, Rests):
            self.levelling = True
            return est["level"] if self.rest is None else self.rest
        pos, speed = np.asarray(est["pos"], float), math.hypot(*est["vel"])
        if self.rest is None or self.rest_pos is None:
            return self._capture_rest(t, est, pos, speed)
        return self._rest_trial(t, pos, speed)

    def _capture_rest(self, t: float, est: dict, pos: np.ndarray, speed: float) -> np.ndarray | None:
        """Take `rest` once the ball has lain still by CENTRE (REST_S at the filter's level, PULL_S at its pull
        once that did not hold it); at `end_by` without it, rest at that anyway: `rolling`, but for a ball still at the first."""
        end_by = self.end_by
        assert end_by is not None  # (`_end_rest` set it)
        if not (math.dist(pos, CENTRE) <= REST_MM and speed <= SETTLE_V):
            self.still = t
        if t - self.still >= (PULL_S if self.tried else REST_S):
            # (the filter's pull and level are in the units its gain scales the tilt by: the tilt that held
            # the ball still is the pull over (1 + gain), not the pull itself)
            src = est["level"] if not self.tried else est["pull"]
            self.rest = np.asarray(src, float) / (1.0 + est["gain"])
            self.rest_pos, self.rest_still = pos.copy(), t
            return self.rest
        if t >= end_by:
            # (after a level that did not hold it, this tilt is one it was never seen to lie on)
            self.levelling, self.rolling = True, self.tried or speed > SETTLE_V
            src = est["pull"] if self.tried else est["level"]
            return np.asarray(src, float) / (1.0 + est["gain"])
        return None

    def _rest_trial(self, t: float, pos: np.ndarray, speed: float) -> np.ndarray | None:
        """Try `rest`: rested at (`levelling`) once the ball has lain still on it for REST_S, within BREAK_MM
        of where it lay when taken (it may roll to a stop there); farther than that the plate does not hold
        it there, and feedback takes it back (`tried`). At `end_by`: rested anyway, `rolling` as it stands."""
        assert self.rest is not None and self.rest_pos is not None
        end_by = self.end_by
        assert end_by is not None  # (`_end_rest` set it)
        drift = math.dist(pos, self.rest_pos)
        if t >= end_by:
            self.levelling = True
            self.rolling = speed > SETTLE_V or drift > BREAK_MM
            return self.rest
        on = self.policy.rests({"ok": False, "level": self.rest})
        if on and speed <= SETTLE_V and drift <= BREAK_MM:
            if t - self.rest_still >= REST_S:
                self.levelling = True
                return self.rest
        else:
            self.rest_still = t
        if drift > BREAK_MM:
            self.rest = self.rest_pos = None
            self.tried = True
            self.still = self.rest_still = t
        return self.rest

    def loop_margin(self) -> LoopMargin | None:
        """How old the command the plate follows may be while the ball is balanced, and while it is put down (control/loopmargin.py). None: no loop is
        closed (on its way to base, the plate let go at its end), or the policy is no feedback law bound to a crank."""
        law = self.policy
        if self.approach is not None or self.levelling or not isinstance(law, StateFeedback) or law.K is None:
            return None
        return loop_margin(law.K, law.omega, law.calm, law.lag)

    def pose(self, t: float, host) -> np.ndarray:
        if self.approach is not None:  # going to base first: the filter runs (the camera reads), nothing is balanced
            plan, t0 = self.approach
            if t - t0 < plan.T:
                self.expected, self.last = _told(host, t).copy(), t
                self._advance(t)
                return plan(t - t0)
            self.approach = None
        dt = 0.0 if self.last is None else t - self.last
        if self.lag <= 0:
            self.expected = _told(host, t).copy()
        self._advance(t)
        if self.lag > 0 and dt > 0:
            self.expected += (_told(host, t) - self.expected) * (1 - np.exp(-dt / self.lag))
        self.last = t
        if self.est.x is not None and t - self.est.seen > LOST:
            self.est.restart()
        state = self._given(t)
        pose = self.base + np.asarray(self.policy(t, state), float)  # a translation: tilts add as they are
        if self.cone is not None:
            pose = self.cone.place(pose)  # (the base's level is a tilt about the pivot too)
        tracked = self.ball is not None and t - self.ball[0] <= LOST
        pose[0] += self.nudge(
            t, None if self.ending or tracked else self.size.still(t)
        )  # a ball at rest shows itself (control/ballgate.py)
        self.levelled = self.levelling and self._rests(pose, state)
        if self.on_pose is not None:
            self.on_pose(t, pose)
        return pose

    def _given(self, t: float) -> dict:
        """What the law is given at t: the filter's estimate; without a ball, and once an ending Balance has put it down, none, and the level it rests at."""
        state = self.est.state()
        if self.play is not None:
            self.play.tick(t, state)
        if self.levelling:
            return {"ok": False, "level": self.lean}
        if not self.ending:
            self.lean = state["level"]
            return state
        rest = self._end_rest(t, state)
        self.put_down = rest is not None
        if rest is None:
            self.lean = state["level"]
            return state
        self.lean = rest
        return {"ok": False, "level": rest}

    def _rests(self, pose: np.ndarray, state: dict) -> bool:
        law = self.policy
        return law.rests(state) if isinstance(law, Rests) else bool(np.abs(pose - self.base).max() < LEVEL_TOL)

    def _advance(self, t: float) -> None:
        """The filter to the tick's time t. A frame polled inside a tick can have been exposed after the tick took
        its time (the camera reads on its own thread): the filter is then past t already and stays there."""
        self.est.predict(max(t, self.est.t), ball_accel(self.expected - self.level, self.k))

    def _goal(self, t: float) -> np.ndarray:
        return self.policy.goal(t) if isinstance(self.policy, Goals) else np.zeros(2)

    def frame(self, f, host) -> None:
        """A frame (plant/sensor.py Frame): read, filtered, kept with its reading.
        A frame can be ahead of the filter: while the machine is not on (stopped,
        a fault, off) or the pose is lost the host asks for no pose, so nothing
        predicted; the filter goes on to it with the host's setpoint (not on:
        the pose the encoders read; lost: the last one there was).
        (host/session/host.py `frame` has clamped a stamp later than the arrival.)"""
        if f.t > self.est.t:
            self.est.predict(f.t, ball_accel(_told(host, f.t) - self.level, self.k))
        read = False
        if f.px is not None:
            if (at := host.belief(f.t)) is None:
                host.unposed, host.unposed_s = host.unposed + 1, None
            else:
                R, x, to = at
                read = True
                if to:
                    host.unposed, host.unposed_s = host.unposed + 1, abs(to)
                f = self._read(
                    f, R, x, host.belief(f.t + to + 1e-6) if to else None
                )  # (1 µs past that tick, however the sum is rounded)
        if self.on_sight is not None:
            self.on_sight(f.t, f.xy, self._goal(f.t), read)
        self.seen = f
        if self.log:
            self.frames.append(f)

    def _read(self, f, R: np.ndarray, x: np.ndarray, known=None):
        """A frame that saw a ball, read on the plate posed R, x, and taken by the filter if the gate takes it; back with the reading. Where that pose was
        worked out, `known` is the plate's (R, x) at the nearest tick: as nothing moves the plate but what is asked of it, and whatever stops it leaves
        it standing on its way, the reading is off by no more than it differs from the one on `known` (unless it was asked out and back since that tick and
        stopped between), and the filter is told so."""
        radius = self.size.radius(f.t, f.px, self.resting_radius(f, R, x))
        xy = self.cam.backproject(f.px, R, x, radius)[:2]
        seen = self.gate.judge(f.t, xy, self.height(f, R, x, radius))
        if seen == "new":
            self.est.restart()
        if seen not in ("track", "new"):
            return f
        self.ball, self.read_mm = (f.t, np.asarray(xy, float)), radius
        other = xy if known is None else self.cam.backproject(f.px, known[0], known[1], radius)[:2]
        blur = float(((other - xy) ** 2).sum())
        self.est.correct(f.t, xy, blur)
        return replace(f, xy=xy)

    def resting_radius(self, f, R: np.ndarray, x: np.ndarray) -> float | None:
        """hw/camera.py Camera.resting_radius of a frame's sighting."""
        return self.cam.resting_radius(f.px, f.d_px, R, x)

    def height(self, f, R: np.ndarray, x: np.ndarray, radius: float) -> float | None:
        """How far above a resting ball's center (mm) the sighting is, on the plate posed R, x, from its apparent
        diameter's distance for a ball of `radius`; None without a diameter to tell."""
        d = f.d_px
        if d is None or not d > 0:
            return None
        p = R.T @ (self.cam.point(f.px, d, radius, R) - x)
        return float(p[2] - self.cam.plate_top - radius)

    def state(self, t: float) -> dict[str, object]:
        """Served-frame snapshot of the live ball estimate (host/served/realframe.py -> host.est)."""
        st = None if self.levelling else self.est.state()
        out: dict[str, object] = {"ok": False}
        if st is not None and st["ok"] and all(math.isfinite(float(v)) for v in (*st["pos"], *st["vel"])):
            out["ok"] = True
            out["pos"] = [float(st["pos"][0]), float(st["pos"][1])]
            out["vel"] = [float(st["vel"][0]), float(st["vel"][1])]
            out["bias"] = [float(st["bias"][0]), float(st["bias"][1])]
            out["sigma"] = float(st["sigma"]) if math.isfinite(float(st["sigma"])) else 0.0
            out["seen"] = None if not math.isfinite(st["seen"]) else float(st["seen"])
        if isinstance(self.policy, Goals):
            out["target"] = [float(v) for v in self._goal(t)]
        if self.read_mm is not None and math.isfinite(self.read_mm):
            out["radius"] = float(self.read_mm)
        out.update(self._camera_overlay(t))
        return out

    def _camera_overlay(self, t: float) -> dict[str, object]:
        """Only draw a recent detection, in the source camera's pixel coordinates."""
        seen = self.seen
        if self.levelling or seen is None or seen.px is None or not (t - seen.t <= LOST):
            return {}
        x, y = float(seen.px[0]), float(seen.px[1])
        if not (math.isfinite(x) and math.isfinite(y)):
            return {}
        out: dict[str, object] = {"px": [x, y], "cam_size": [int(self.cam.w), int(self.cam.h)]}
        if seen.d_px is not None and math.isfinite(float(seen.d_px)):
            out["d_px"] = float(seen.d_px)
        return out
