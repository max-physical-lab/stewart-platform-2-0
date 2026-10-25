"""Catch's host-thread paths called once before a run, on copies (the mode's own state untouched).

Their numba kernels (Balance's filter, controller and camera: balance/kfkernel.py, ctlkernel.py, camkernel.py) load
from the cache at their first call. In a trial Catch runs first, so the load fell on the host's tick: the first frame
after the release (2.9 ms) and the hand-off's ticks (4.7 ms), against the host's 1.25 ms (oscar; the same trial run a
second time in the process: ≤ 1.3 ms). The live host warms its frames' IK the same way (host/warming.py).
Then the objects built so far (the plant, the tables) are frozen out of the garbage collector: a full collection
over them took 16–48 ms, any tick it fell on (gc.freeze: they are never collected, the later ones are).
"""

from __future__ import annotations

import copy
import gc

import numpy as np

from balance.sensor import Frame

EVERY = 1 / 120  # s between the frames shown


def warm(catch, host) -> None:
    """A ball falling onto the plate center seen by copies of Catch's flight filter, then handed to a copy of its
    Balance, which reads it on the plate and poses."""
    frame, top, t1 = _flight(catch, host, catch.r)
    keep = {id(catch): catch, id(catch.cam): catch.cam}
    bal = copy.deepcopy(catch.balance, dict(keep))
    bal.log = False
    bal.take(t1, host, {"pos": top, "vel": np.zeros(3), "seen": t1})
    for k in range(4):
        t = t1 + k * EVERY
        bal.frame(frame(t, 0.0), host)
        bal.pose(t, host)
    del bal
    if hasattr(catch, "u_after"):  # steer's certified tilt (catching/tiltcap.py): its table read before the tick needs it
        from .steerdrive import _model
        from .tiltcap import at_home, fit

        base = np.array([0.0, 0.0, 30.0, 0.0, 0.0, 0.0])
        at_home(base)  # (the tick's guard and its clamp: the table read, the bisects and the scaling run once)
        fit(base + [0.0, 0.0, 0.0, 0.0, 20.0, 0.0], base)
        _model()  # (the drive check's dynamics: 75 ms at a trial's first plan, catching/steerdrive.py)
    if hasattr(catch, "warm_tick"):  # FilteredCatch's tick: the shield's and the drive filter's kernels (catching/filtered.py: ~120 ms at the first pose())
        catch.warm_tick()
    _freeze()


def warm_flight(mode, host, r: float) -> None:
    """The flight filter's part alone (Return: host/returner.py has no Balance), r the ball's radius mm."""
    _flight(mode, host, r)
    _freeze()


def _flight(mode, host, r: float):
    """A copy of mode.flight sees a ball fall onto the plate center -> (frame(t, h), the plate top, the time after)."""
    t0 = host.t
    R, _ = host.belief(t0)
    keep = {id(mode): mode, id(mode.cam): mode.cam}  # not copied: the filter's surface is the mode's bound method
    # (a copied mode's worker connection, garbage-collected, closed the real one's descriptor: catching/offtick.py)
    return _fall(copy.deepcopy(mode.flight, dict(keep)), mode.cam, R, r, t0)


def _fall(flight, cam, R, r: float, t0: float):
    """`flight` sees a ball fall onto the plate center (cam, rotation R, ball radius r mm) from t0 -> (frame(t, h), the plate top, the time after)."""
    top = np.asarray(cam.center, float) + [0.0, 0.0, cam.plate_top + r]

    def frame(t: float, h: float) -> Frame:
        p = top + [0.0, 0.0, h]
        px = cam.project(p, R)
        return Frame(t, t, px, np.zeros(2), d_px=cam.diameter(p, R, r, px))

    for k in range(6):
        flight.frame(frame(t0 + k * EVERY, 200.0 - 40.0 * k), R)
        flight.at(t0 + (k + 1) * EVERY)
    return frame, top, t0 + 6 * EVERY


def balance_for(ball: str, rig: dict, cam):
    """-> (Balance, Host): the Balance mode a Catch trial or the live Catch builds (catching/trial.py, rl/catchplan.py build), on a Host at
    the base pose with no machine: only the mode's own kernels run on it."""
    from dataclasses import replace

    from balance.ball import BALLS
    from balance.control import Balancer, ControlSpec
    from balance.estimator import KFSpec
    from balance.scenarios import lag
    from host.host import Host
    from host.modes import Balance

    from .machine import assets

    nominal = BALLS[ball]
    home = np.asarray(assets()[1]["home"]["pose"], float)
    cap = float(assets()[1]["home"]["balance"]["balls"][ball]["cap"])
    control = replace(ControlSpec(), tilt_max=min(ControlSpec().tilt_max, cap))
    pivot = np.array([0.0, 0.0, cam.plate_top + (1 + nominal.k) * nominal.radius * 1e3])  # balance/control.py pivot
    bal = Balance(Balancer(nominal.k, pivot, control), nominal.k, nominal.radius * 1e3, cam, KFSpec(), lag(ball), base=home)
    host = Host(rig)
    host.mode, host.setpoint = bal, home.copy()
    return bal, host


def warm_balance_kernels(rig: dict, ball: str = "golf") -> None:
    """Balance's filter, controller and camera kernels (balance/kfkernel.py, ctlkernel.py, camkernel.py) loaded from the cache on a throwaway
    Balance reading a ball on the plate: a process with no Catch yet (the live server): the first frame was 14-60 ms and the first pose
    6-8 ms on the tick (budget 1.25 ms). Freezes nothing."""
    from balance.ball import BALLS
    from balance.camera import Camera

    cam = Camera(rig)
    bal, host = balance_for(ball, rig, cam)
    bal.log = False
    R, _ = host.belief(host.t)
    r = BALLS[ball].radius * 1e3
    top = np.asarray(cam.center, float) + [0.0, 0.0, cam.plate_top + r]
    bal.take(0.0, host, {"pos": top, "vel": np.zeros(3), "seen": 0.0})
    for k in range(4):
        t = k * EVERY
        px = cam.project(top, R)
        bal.frame(Frame(t, t, px, np.zeros(2), d_px=cam.diameter(top, R, r, px)), host)
        bal.pose(t, host)


def warm_worker() -> None:
    """The planner's worker (catching/offwire.py _serve): the flight filter's kernels, and the shield FilteredCatch's pull-in reads there
    (`filtered.shield_for`, the default wait pose's)."""
    from balance.ball import BALLS
    from balance.camera import Camera

    from .filtered import shield_for
    from .machine import assets, wait_z

    warm_flight_kernels(Camera(assets()[0]), BALLS["golf"])
    wait = np.asarray(assets()[1]["home"]["pose"], float).copy()
    wait[2] = wait_z()
    shield_for(wait).cap_any(np.zeros((1, 6)))


class _Plan:
    """A mode's plate as the flight filter reads it, stubbed (host/flightkernel.py PlanSurface: the plan in force, packed for `propagate`)."""

    def __init__(self):
        from .traj import Path

        self.path, self.z_off = Path(0.0, 0.0).cruise(1.0), 0.0

    def _surface(self, t: float) -> tuple[float, float]:
        return self.z_off + self.path.at(t), self.path.at(t, 1)


def warm_flight_kernels(cam, ball) -> None:
    """The flight filter's numba kernels (host/flightkernel.py: `substep` and `contact` on any surface, `propagate` on a plan's; host/wallkernel.py: the rally's lift) loaded
    from the cache on throwaway flights, a plain surface and a plan's, in a process with no mode yet: the live server's build (host/report.py
    warm) and the planner's worker (catching/offwire.py _serve). Catch, Return and Rally share them (the lift is Rally's): their first frame was 2.8 ms and the
    first prediction 7.4 ms on the tick (budget 1.25 ms). Touches no mode and freezes nothing."""
    from host import wallkernel
    from host.flight import SUB, Flight, PlanSurface

    plan = _Plan()
    for surface in (lambda t: (-np.inf, 0.0), PlanSurface(plan, plain=_Plan._surface)):
        _fall(Flight(cam, ball, surface), cam, np.eye(3), ball.radius * 1e3, 0.0)
    f = Flight(cam, ball, plan._surface)  # the rally filter's (host/wallflight.py) kernel, the strike's spin's Magnus lift (host/wallkernel.py)
    wallkernel.substep(np.zeros(6), np.eye(6), SUB, f._prm, np.array([0.0, 40.0, 20.0]), 0.01, np.empty(6), np.empty((6, 6)))


def _freeze() -> None:
    gc.unfreeze()  # (a caller that froze before: its objects collectable again; catching/trial.py run unfreezes after)
    gc.collect()
    gc.freeze()
