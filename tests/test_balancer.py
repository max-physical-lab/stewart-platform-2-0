"""control/balancer.py Balancer: the integral's dwell gate (the law itself: control/ctlkernel.py)."""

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
