"""Crank angles no platform pose fits (a platform folded through itself, an
encoder gone wrong): the host holds the cranks where they were, refuses
Enable and modes, and finds the pose again from where it is (host/host.py)."""

import numpy as np
import pytest

from host.host import Host
from host.live import Live
from host.machine import Status

FOLDED = np.array([-3, 0, 3, -1.5, 1.5, 0.0])  # no pose fits, on any branches (all six at −3.0 do: legs folded)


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



def test_a_platform_folded_through_a_leg_has_a_pose_but_is_not_driven(rig_json):
    # released at a yaw of 45°, leg 4 falls past its toggle onto its other branch (measured at rest: the
    # encoders read the other candidate within 0.0024 rad): before, FK found no pose and the host was lost
    # for good ("did not converge", Enable refused); now it knows the pose and why it cannot drive from there
    h = Host(rig_json, 800.0)
    world = np.array([-19.17, 29.62, -49.01, -6.71, -2.21, 54.52])
    cands, ok = h.ik._candidates(world)
    assert ok.all()
    branch = h.ik.branch.copy()
    branch[4] = 1 - branch[4]
    q = cands[branch, np.arange(6)]
    h.tick(0.0, Status(np.zeros(6), q, "off"))
    assert h.folded == [4] and h.lost is not None and "leg 4 is folded" in h.lost and np.abs(h.measured() - world).max() < 1e-6
    h.tick(0.01, Status(np.full(6, 0.01), q, "on"))
    assert h.lost and h.mode.__class__.__name__ == "Hold"  # still refuses to drive
    home = h.ik.solve(np.array([0, 0, 30, 0, 0, 0.0]))
    h.tick(0.02, Status(np.full(6, 0.02), home, "off"))  # lifted back by hand
    assert h.lost is None and h.folded is None and np.allclose(h.measured(), [0, 0, 30, 0, 0, 0], atol=1e-6)
