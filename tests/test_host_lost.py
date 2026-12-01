"""host/session/host.py: crank angles with no platform pose (encoders gone wrong) make the host lost; while lost it sends the cranks it had
when it lost the pose, whatever the encoders say next; a pose found again is held where it is (Hold there, not the old setpoint)."""

from dataclasses import replace

import numpy as np

from host.session.host import Hold, Host
from host.link.wiremsg import Status
from host.base.rate import HOST_HZ
from core.rig import rig_of


def _at(st: Status, k: int, **kw) -> Status:
    return replace(st, t=np.full(6, k / HOST_HZ), **kw)


def test_lost_holds_the_cranks_it_had_and_a_found_pose_is_held_where_it_is():
    h = Host(rig_of())
    q0 = h.ik.solve(np.zeros(6), np.zeros(6))
    st = Status(t=np.zeros(6), q=q0, state="off")
    h.tick(0.0, st)
    assert h.lost is None
    bad = q0.copy()
    bad[0] += 2.0  # one crank 115° off: no pose on any branch
    held = h.tick(1 / HOST_HZ, _at(st, 1, q=bad))
    assert h.lost and "no platform pose" in h.lost
    for k, q in ((2, bad), (3, bad + 0.1)):  # enabled, and the reads move: the cranks stay
        assert np.array_equal(h.tick(k / HOST_HZ, _at(st, k, q=q, state="on")), held) and h.lost
    out = h.tick(4 / HOST_HZ, _at(st, 4, q=q0, state="on"))
    assert h.lost is None and isinstance(h.mode, Hold) and np.allclose(out, q0)
    assert np.allclose(h.setpoint, 0, atol=1e-6)  # the pose it found, pose 0 here
