"""host/session/host.py: a motion a status gap (or a loss) cuts is not silent. The machine's stale status goes to "fault" without a
declared loss; on the way back "on" the mode becomes Hold where the machine stands (a resumed trajectory would start from a pose the
machine no longer has), and `cancelled` says which motion was dropped and why, until the next motion runs. The frame carries it
(hostframe.block). Before, the drop was silent."""

import numpy as np

from tests import built
from host.base.linkvocab import Status
from host.session.host import Host
from hwc.serve.machine.modes import Follow, Hold
from kin.crank import ZERO


def _status(t: float, q: np.ndarray, state: str = "on", fault: str | None = None) -> Status:
    return Status(
        t=np.full(6, t), q=q, state=state, drives=("on",) * 6 if state == "on" else ("off",) * 6, fault=fault, now=t
    )


def test_a_motion_cut_by_a_status_gap_is_held_and_said_until_the_next_motion():
    host = Host(built.fresh_rig(), 800)
    q_hold = host.ik.solve(ZERO, np.zeros(host.ik.n))
    dt = 1 / 800
    t = 0.0
    for _ in range(20):  # on, holding: the mode is Hold, nothing is cut
        t += dt
        host.tick(t, _status(t, q_hold))
    assert host.cancelled is None
    host.mode = Follow(lambda s: ZERO + np.array([0, 0, 10.0 * s, 0, 0, 0.0]))  # a running motion
    for _ in range(20):
        t += dt
        host.tick(t, _status(t, q_hold))
    assert isinstance(host.mode, Follow) and host.cancelled is None
    gap = "link lost: no status for 55 ms (the G474 last said on)"
    for _ in range(40):  # the status is stale: state fault, no loss declared
        t += dt
        host.tick(t, _status(t, q_hold, state="fault", fault=gap))
    assert host.resynced == 0
    t += dt
    host.tick(t, _status(t, q_hold))  # back on: the motion does not resume, the machine holds where it is
    assert isinstance(host.mode, Hold) and host.resynced == 1
    assert (
        host.cancelled is not None
        and "Follow" in host.cancelled
        and "link lost" in host.cancelled
        and "re-issue" in host.cancelled
    )
    for _ in range(5):
        t += dt
        host.tick(t, _status(t, q_hold))
    assert host.cancelled is not None  # still said while the machine holds
    host.mode = Follow(lambda s: ZERO)  # the operator runs a motion again
    t += dt
    host.tick(t, _status(t, q_hold))
    assert host.cancelled is None


def test_a_hold_cut_by_a_gap_is_not_reported_as_a_cancelled_motion():
    host = Host(built.fresh_rig(), 800)
    q_hold = host.ik.solve(ZERO, np.zeros(host.ik.n))
    dt = 1 / 800
    t = 0.0
    for _ in range(5):
        t += dt
        host.tick(t, _status(t, q_hold))
    for _ in range(5):
        t += dt
        host.tick(t, _status(t, q_hold, state="fault", fault="link lost: no status for 55 ms"))
    t += dt
    host.tick(t, _status(t, q_hold))
    assert host.resynced == 1 and host.cancelled is None


def test_the_frame_block_carries_the_cancelled_motion():
    from host.session import hostframe

    host = Host(built.fresh_rig(), 800)
    host.cancelled = (
        "Follow cancelled at t=1.000 s: the machine was link lost: x; it holds where it is, re-issue the motion"
    )
    blk = hostframe.block(host, _status(1.0, host.q), silence=hostframe.NO_SILENCE)
    assert blk["cancelled"] == host.cancelled
