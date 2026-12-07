"""control/ctlkernel.py `brake`: the law brakes in time for a stop at the target, and leaves everything else alone."""

import math

import numpy as np

from control.balancer import Balancer, ControlSpec
from control.ctlkernel import brake

K, PIV = 2 / 5, np.array([0.0, 0.0, 10.0])


def _brake(b: Balancer, w, e, vel) -> np.ndarray:
    """The guard on w at target offset e (mm) and ball velocity vel, the plate at rest (z = 0)."""
    return np.array(brake(e[0], e[1], vel[0], vel[1], 0.0, 0.0, w[0], w[1], b.spec.guard * b.a_cap, b.w_cap, b.spec.allow, 0.0, 0.0, math.inf))


def test_brakes_when_a_stop_no_longer_fits():
    b = Balancer(K, PIV, ControlSpec())
    w = _brake(b, (0.0, 0.0), (20.0, 0.0), (-300.0, 0.0))  # 300 mm/s toward the target with 20 mm left: needs ~2300 mm/s², over the cap
    assert w[0] > 0.9 * b.w_cap and w[1] == 0  # braking = jerk away from the target, as hard as allowed


def test_leaves_alone_what_stops_in_time_or_leaves():
    b = Balancer(K, PIV, ControlSpec())
    w0 = np.array([-5e3, 0.0])
    slow = _brake(b, w0, (40.0, 0.0), (-50.0, 0.0))  # stops within 2 mm
    away = _brake(b, w0, (40.0, 0.0), (+300.0, 0.0))  # not closing
    off = Balancer(K, PIV, ControlSpec(guard=0.0))
    assert np.array_equal(slow, w0) and np.array_equal(away, w0)
    assert off.spec.guard == 0.0


def test_the_guard_speeds_up_a_large_offset_stop():
    """60 mm at rest: the unguarded law overshoots by several mm, the guarded one by under 3."""

    def worst_overshoot(spec):
        b = Balancer(K, PIV, spec)
        pos, vel, t, dt, low = np.array([60.0, 0.0]), np.zeros(2), 0.0, 0.002, 0.0
        for _ in range(int(1.5 / dt)):
            b(t, {"ok": True, "pos": pos, "vel": vel, "bias": np.zeros(2)})
            vel = vel + b.a * dt  # the plate gives exactly the commanded acceleration
            pos = pos + vel * dt
            low, t = min(low, pos[0]), t + dt
        return -low

    assert worst_overshoot(ControlSpec()) < worst_overshoot(ControlSpec(guard=0.0)) - 1.0
