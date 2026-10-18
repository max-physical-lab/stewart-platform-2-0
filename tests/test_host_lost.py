"""Crank angles no platform pose fits (a platform folded through itself, an
encoder gone wrong): the host holds the cranks where they were, refuses
Enable and modes, and finds the pose again from where it is (host/host.py)."""

import numpy as np
import pytest

from host.host import Host
from host.live import Live
from host.machine import Status

FOLDED = np.full(6, -3.0)  # cranks swung half a turn


def test_lost_freezes_the_cranks_until_found(rig_json):
    h = Host(rig_json, 800.0)
    home = h.q.copy()
    h.tick(0.0, Status(np.zeros(6), home.copy(), "off"))
    q1 = h.tick(0.01, Status(np.full(6, 0.01), FOLDED, "off"))
    assert h.lost and "no platform pose" in h.lost and np.allclose(q1, FOLDED)  # held where it was lost
    q2 = h.tick(0.02, Status(np.full(6, 0.02), FOLDED - 0.2, "off"))  # still moving (falling): not followed
    assert np.allclose(q2, q1)
    h.tick(0.03, Status(np.full(6, 0.03), home, "on"))
    assert h.lost is None and np.abs(h.setpoint).max() < 1e-6 and h.resynced == 1  # found, on: held there


def test_a_session_refuses_enable_and_modes_while_lost(rig_json):
    s = Live(rig_json, lambda m: None, seed=0)
    s.runner.advance(s.plant.t + 0.05)
    s.host.lost = "test"
    for msg in ({"type": "power", "action": "enable"}, {"type": "mode", "mode": "stream"}):
        with pytest.raises(ValueError, match="pose is unknown"):
            s._apply(msg)
    s.runner.advance(s.plant.t + 0.05)
    assert s.host.lost is None  # the tick finds it again where it lies

