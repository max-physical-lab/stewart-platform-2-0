"""The hand-coded Catch (catching/steer.py SteerCatch, the live host's) as the policy of a CatchEnv: G1's fidelity gate.

Each env gets the Catch mode the plant's trial builds (catching/trial.py `setup`: the nominal ball, the host's camera, the
Balance behind it with the certified tilt cap and the fitted lag) on a real `Host` (host/host.py) used only as the planner
keeps its books on it (setpoint, the tick history its belief reads, the frames): no machine, no plant. Every host tick the
frames that have reached the host (the env's in-flight buffer: arrival ≤ the tick) go to `host.frame` as the plant's
Frames (pixel, apparent diameter, stamp), then `catch.pose(t, host)`: the setpoint the env takes (CatchEnv.step_pose at
policy_hz 800, the host's rate, so every tick is the planner's own).
Time is the env's from the release; the planner's first `rise + WARMUP` s (rising to the wait pose, then waiting) are run
before it, as the plant's runner does, the env's plate already at the wait pose.
"""

from __future__ import annotations

import json
from dataclasses import replace

import numpy as np

from balance.ball import BALLS
from balance.camera import Camera
from balance.control import Balancer, ControlSpec
from balance.estimator import KFSpec
from balance.scenarios import lag as fit_lag
from balance.sensor import Frame
from catching.machine import assets
from catching.steer import SteerCatch
from catching.tickwarm import warm
from catching.trial import WARMUP
from host.catchspec import CatchSpec
from host.flight import FlightSpec
from host.host import Host
from host.modes import Balance

from . import law as L


def build(ball: str, rig: dict, plate_top: float, spec: CatchSpec = CatchSpec(), kind: type[SteerCatch] = SteerCatch) -> tuple[SteerCatch, Host]:
    """The plant's Catch for `ball`, on a Host at the base pose."""
    from catching.plan import warm as plan_warm

    plan_warm()
    nominal = BALLS[ball]
    home = np.asarray(assets()[1]["home"]["pose"], float)
    host = Host(rig)
    cam = Camera(rig)
    cap = float(assets()[1]["home"]["balance"]["balls"][ball]["cap"])
    control = replace(ControlSpec(), tilt_max=min(ControlSpec().tilt_max, cap))
    pivot = np.array([0.0, 0.0, plate_top + (1 + nominal.k) * nominal.radius * 1e3])  # balance/control.py pivot
    bal = Balance(Balancer(nominal.k, pivot, control), nominal.k, nominal.radius * 1e3, cam, KFSpec(), fit_lag(ball), base=home)
    catch = kind(nominal, cam, bal, spec, FlightSpec())
    host.mode = catch
    host.setpoint = home.copy()
    return catch, host


class PlannerPolicy:
    """One Catch per env (n of them, balls[i] the i-th's); `act(t, env)` -> (n, 6) poses (mm, deg)."""

    def __init__(self, balls: list[str], plate_top: float, spec: CatchSpec = CatchSpec()):
        rig = json.loads((L.ASSETS / "rig.json").read_text())
        self.n, self.mode = len(balls), []
        for b in balls:
            catch, host = build(b, rig, plate_top, spec)
            self.mode.append((catch, host))
        self.sent = [0.0] * self.n  # stamp of the last frame delivered, per env
        self.rate = 800.0
        self.t_warm = -(spec.rise + WARMUP)
        self.warmed = False

    def preroll(self) -> None:
        """The planner's rise to the wait pose and its wait, before the release (env time < 0)."""
        for catch, host in self.mode:
            t, dt = self.t_warm, 1.0 / self.rate
            while t < -1e-9:
                self._tick(catch, host, t)
                t += dt
            if not self.warmed:
                warm(catch, host)
        self.warmed = True

    @staticmethod
    def _tick(catch, host, t: float) -> np.ndarray:
        host.t = t
        pose = np.asarray(catch.pose(t, host), float)
        host.setpoint = pose.copy()
        host._keep(t)  # the tick history belief reads (host/host.py)
        return pose

    def act(self, t: float, env) -> np.ndarray:
        out = np.empty((self.n, 6))
        for i, (catch, host) in enumerate(self.mode):
            host.t = t
            m = env.fn[i]
            for q in range(m):  # frames due by this tick, in order
                f = env.fq[i, q]
                if f[1] <= t + 1e-12 and f[0] > self.sent[i]:
                    self.sent[i] = f[0]
                    host.frame(Frame(float(f[0]), float(f[1]), np.array([f[2], f[3]]), np.zeros(2), d_px=float(f[4])))
            out[i] = self._tick(catch, host, t)
        return out
