"""control/balancer.py Balancer: the integral's dwell gate and the anti-windup (the law itself: control/ctlkernel.py)."""

import numpy as np

from control.balancer import Balancer, ControlSpec

PIVOT = (0.0, 0.0, 60.0)


def test_the_integral_waits_i_dwell_after_the_gate_opens_and_starts_over_when_it_closes():
    spec = ControlSpec(i_band=40.0, i_speed=60.0, i_dwell=0.1)
    b = Balancer(0.4, PIVOT, spec)
    still = {"ok": True, "pos": np.array([20.0, 0.0]), "vel": np.zeros(2), "bias": np.zeros(2), "sigma": 0.5, "seen": 0.0}
    b(0.0, still)
    for i in range(1, 80):
        b(i * 1e-3, still)
    assert b.ie[0] == 0 and abs(b.hold - 0.079) < 1e-9  # 79 ms open: nothing integrated yet
    for i in range(80, 130):
        b(i * 1e-3, still)
    assert b.ie[0] > 0
    b(0.130, {**still, "vel": np.array([200.0, 0.0])})  # too fast: the gate shuts, the wait starts over
    assert b.hold == 0
    ie = b.ie[0]
    for i in range(131, 180):
        b(i * 1e-3, still)
    assert b.ie[0] == ie  # 49 ms open again


def test_antiwindup_follows_the_executed_tilt_and_stops_pushing_into_the_clip():
    """Balancer.executed (spec.antiwindup): a becomes the executed tilt's acceleration and w loses exactly its part
    along the cut (commanded − executed) when it pushes into it; the tilt asked for changes nothing; off: a no-op."""
    from dataclasses import replace

    from control.balancer import tilt_for

    k, c, a0, w0 = 0.4, np.array([0.0, 0.0, 72.87]), np.array([1200.0, 300.0]), np.array([5000.0, -2000.0])
    bal = Balancer(k, c, replace(ControlSpec(), antiwindup=True))
    bal.a, bal.w = a0.copy(), w0.copy()
    roll, pitch = tilt_for(a0, k, bal.spec.tilt_max)
    bal.executed(roll, pitch)  # nothing clipped
    np.testing.assert_array_equal(bal.a, a0)
    np.testing.assert_array_equal(bal.w, w0)
    bal.executed(roll, 0.6 * pitch)  # the shield cut the pitch
    np.testing.assert_allclose(tilt_for(bal.a, k, bal.spec.tilt_max), [roll, 0.6 * pitch], atol=1e-9)
    u = (a0 - bal.a) / np.hypot(*(a0 - bal.a))
    assert w0 @ u > 0  # it pushed into the cut ...
    np.testing.assert_allclose(bal.w, w0 - (w0 @ u) * u, atol=1e-9)  # ... and no longer does; the rest of w stays
    off = Balancer(k, c, ControlSpec())
    off.a = a0.copy()
    off.executed(roll, 0.0)
    np.testing.assert_array_equal(off.a, a0)
