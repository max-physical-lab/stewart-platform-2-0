"""Balance: the host keeps a ball on the plate (camera -> filter -> balancer).

Each tick the estimator (control/estimator.py) is advanced to now with the
input it believed held since the last tick, the policy (control/balancer.py
Balancer, or any (t, estimate) -> pose) picks the next pose from the
estimate, and the estimator learns what that pose will do to the ball.
Frames update the estimator whenever they reach the host: the ball's pixel
read back onto the plate through the host's belief of the plate pose at the
exposure (host/session/host.py belief; hw/camera.py backproject).

The input model: the ball's acceleration on a plate at the pose the host
expects the platform to have, the setpoint through a first-order lag `lag`
(s; 0: the setpoint itself). The policy sees only the estimate. A ball no
frame has seen for LOST s is forgotten (taken away, fallen off, hidden):
the estimate starts over at the next sighting, the policy has none until
then (control/balancer.py: it levels the plate). A sighting that is not the
ball on the plate (in the air, not where it can have got to: control/ballgate.py)
is kept (the camera saw it) but not read onto the plate. A still outline that may
be a ball of another size gets the plate moved under it once (ballgate.Nudge).

The ball's acceleration per tilt is read from the frames as it rolls (control/gainest.py, KFSpec.gain_sd > 0): each window that reads it anew
hands the filter's input model and the policy (Regains) the new k = 1/G − 1, so no one has to name the ball.
"""

from __future__ import annotations

from dataclasses import replace
import math
from typing import Callable

import numpy as np

from hw.camera import Camera
from host.base.policyhooks import Goals, Regains, Sees
from control.ballgate import BallGate, BallSize, Nudge
from control.estimator import BallKF, KFSpec, ball_accel
from control.gainest import GainEst
from host.session.modectx import KF

Policy = Callable[[float, dict], np.ndarray]  # (t, estimate) -> pose [mm, deg]


LOST = 0.5  # s without a sighting
LEVEL_TOL = 0.02  # mm and deg: an ending Balance this close to its base is level


class Balance:
    label = "balance"  # the session mode it is (host/contract/modereg.py)
    ending = levelled = False  # `end` was called; the plate is level again since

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
    ):
        """`base`: the pose it balances about (the live machine: home); `approach`
        (plan, t0): a planned move there first (host/rules/plan.py), from host time t0; `level`: the offset in `base` that cancels the base's
        lean against gravity, taken off the input model (a pose at `base` pushes the ball nowhere)."""
        self.policy = policy
        self.k = k
        self.radius = radius_mm
        self.cam = camera
        self.lag = lag
        self.log = log
        self.base = np.zeros(6) if base is None else np.asarray(base, float)
        self.approach = approach
        self.level = np.zeros(6) if level is None else np.asarray(level, float)
        self.kf = kf
        self.est = BallKF(k, kf)
        self.gain = GainEst(1 / (1 + k), kf.gain_sd, kf.meas_mm**2) if kf.gain_sd > 0 else None
        self.gate, self.size, self.nudge = BallGate(), BallSize(radius_mm), Nudge()
        self.expected = np.zeros(6)  # pose the host expects (lagged setpoint)
        self.last = None
        self.frames = []  # every frame that reached the host, with its reading (if log)
        self.ball: tuple[float, np.ndarray] | None = (
            None  # the last sighting the gate took: (exposure s, [x, y] mm on the plate)
        )
        self.seen = None  # the last of them
        self.read_mm: float | None = None  # the ball radius the last one taken was read with
        # a trial's meter: each frame that saw a ball, as (exposure s, its offset; None: the gate did not take it)
        self.on_sight: Callable[[float, np.ndarray | None], None] | None = None

    def end(self) -> None:
        """The balancing is over (a trial's time is up): from the next tick the law has no estimate, so the plate goes level at
        its `level` rate (then `levelled`), and no frame is scored."""
        self.ending, self.on_sight = True, None

    def pose(self, t: float, host) -> np.ndarray:
        if self.approach is not None:  # going to base first: the filter runs (the camera reads), nothing is balanced
            plan, t0 = self.approach
            if t - t0 < plan.T:
                self.expected, self.last = host.setpoint.copy(), t
                self._advance(t)
                return plan(t - t0)
            self.approach = None
        dt = 0.0 if self.last is None else t - self.last
        if self.lag <= 0:
            self.expected = host.setpoint.copy()  # what the host sent last tick
        self._advance(t)
        if self.lag > 0 and dt > 0:
            self.expected += (host.setpoint - self.expected) * (1 - np.exp(-dt / self.lag))
        self.last = t
        self._forget_if_lost(t)
        pol = self.policy
        if isinstance(pol, Sees):
            pol.see(host.reads(t, self.base))
        state = {"ok": False} if self.ending else self.est.state()
        pose = self.base + np.asarray(self.policy(t, state), float)  # a translation: tilts add as they are
        tracked = self.ball is not None and t - self.ball[0] <= LOST
        pose[0] += self.nudge(
            t, None if self.ending or tracked else self.size.still(t)
        )  # a ball at rest shows itself (control/ballgate.py)
        self.levelled = self.ending and bool(np.abs(pose - self.base).max() < LEVEL_TOL)
        return pose

    def _forget_if_lost(self, t: float) -> None:
        """A ball not seen for LOST s is forgotten (and its gain, when read: the next ball may be another)."""
        if self.est.x is None or t - self.est.seen <= LOST:
            return
        self.est = BallKF(self.k, self.kf)
        if self.gain is not None:
            self.gain.reset()  # (read from the believed ball's again)
            self._regain()

    def _advance(self, t: float) -> None:
        """The filter to the tick's time t. A frame polled inside a tick can have been exposed after the tick took
        its time (the camera reads on its own thread): the filter is then past t already and stays there."""
        self._predict(max(t, self.est.t), self.expected - self.level)

    def _predict(self, t: float, pose: np.ndarray) -> None:
        """The filter (and the gain's reader) to t, with the input of a plate held at `pose` since."""
        self.est.predict(t, ball_accel(pose, self.k))
        if self.gain is not None:
            self.gain.input(t, ball_accel(pose, 0.0))

    def _regain(self) -> None:
        """The gain read anew: the filter's input model and the policy take k = 1/G − 1 from the next tick."""
        assert self.gain is not None
        self.k = 1 / self.gain.G - 1
        pol = self.policy
        if isinstance(pol, Regains):
            pol.regain(self.k)

    def _off(self, t: float) -> np.ndarray:
        assert self.ball is not None
        pol = self.policy
        return self.ball[1] - (pol.goal(t) if isinstance(pol, Goals) else 0.0)

    def frame(self, f, host) -> None:
        """A frame (plant/sensor.py Frame): read, filtered, kept with its reading.
        A frame can be ahead of the filter: while the machine is not on (stopped,
        a fault, off) or the pose is lost the host asks for no pose, so nothing
        predicted; the filter goes on to it with the host's setpoint (not on:
        the pose the encoders read; lost: the last one there was).
        (host/session/host.py `frame` has clamped a stamp later than the arrival.)"""
        if f.t > self.est.t:
            self._predict(f.t, host.setpoint - self.level)
        if f.px is not None:
            R, x = host.belief(f.t)
            radius = self.size.radius(f.t, f.px, self.resting_radius(f, R, x))
            xy = self.cam.backproject(f.px, R, x, radius)[:2]
            seen = self.gate.judge(f.t, xy, self.height(f, R, x, radius))
            if seen == "new":
                self.est.restart()
            took = seen in ("track", "new")
            if took:
                self.ball, self.read_mm = (f.t, np.asarray(xy, float)), radius
            if self.on_sight is not None:
                self.on_sight(f.t, self._off(f.t) if took else None)
            if took:
                f = replace(f, xy=xy)
                self.est.correct(f.t, f.xy)
                if self.gain is not None:
                    self.gain.noise = (
                        self.est.noise_var()
                    )  # (the prior weighs as much as the frames' noise says a window is worth)
                if self.gain is not None and self.gain.frame(f.t, f.xy):
                    self._regain()
        self.seen = f
        if self.log:
            self.frames.append(f)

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
        st = None if self.ending else self.est.state()
        out: dict[str, object] = {"ok": False}
        if st is not None and st["ok"] and all(math.isfinite(float(v)) for v in (*st["pos"], *st["vel"])):
            out["ok"] = True
            out["pos"] = [float(st["pos"][0]), float(st["pos"][1])]
            out["vel"] = [float(st["vel"][0]), float(st["vel"][1])]
            out["bias"] = [float(st["bias"][0]), float(st["bias"][1])]
            out["sigma"] = float(st["sigma"]) if math.isfinite(float(st["sigma"])) else 0.0
            out["seen"] = None if not math.isfinite(st["seen"]) else float(st["seen"])
        pol = self.policy
        if isinstance(pol, Goals):
            goal = pol.goal(t)
            out["target"] = [float(goal[0]), float(goal[1])]
        if self.read_mm is not None and math.isfinite(self.read_mm):
            out["radius"] = float(self.read_mm)
        out.update(self._camera_overlay(t))
        return out

    def _camera_overlay(self, t: float) -> dict[str, object]:
        """Only draw a recent detection, in the source camera's pixel coordinates."""
        seen = self.seen
        if self.ending or seen is None or seen.px is None or not (t - seen.t <= LOST):
            return {}
        x, y = float(seen.px[0]), float(seen.px[1])
        if not (math.isfinite(x) and math.isfinite(y)):
            return {}
        out: dict[str, object] = {"px": [x, y], "cam_size": [int(self.cam.w), int(self.cam.h)]}
        if seen.d_px is not None and math.isfinite(float(seen.d_px)):
            out["d_px"] = float(seen.d_px)
        return out
