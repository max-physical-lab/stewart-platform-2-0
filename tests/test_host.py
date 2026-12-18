"""The host (host/session/host.py) and the simulated machine behind it (host/emu/cmachine.py: the G474's C firmware)."""

import inspect

import numpy as np
import pytest

from core.profile import min_jerk
from kin.crank import CrankIK
from plant.plant import Plant
import host.session.host as host_module
from host.session.host import Follow, Hold, Host
from host.emu.cmachine import CMachine
from host.session.runner import Runner
from tests.stories import POSES


def test_fk_inverts_the_crank_ik(rig_json):
    ik = CrankIK(rig_json)
    for pose in POSES:
        q = ik.solve(pose, np.zeros(6))
        assert np.abs(ik.forward(q) - pose).max() < 1e-8, pose
        assert np.abs(ik.forward(q, np.add(pose, 0.5)) - pose).max() < 1e-8  # the chord, warm


def test_the_host_holds_the_last_reachable_setpoint(rig_json):
    host = Host(rig_json)
    m = CMachine(None)
    host.mode = Hold([0, 0, 10, 0, 0, 0])
    q = host.tick(0.0, m.status())
    assert not host.unreachable
    host.mode = Hold([0, 0, 200, 0, 0, 0])
    assert np.array_equal(host.tick(1e-3, m.status()), q) and host.unreachable
    assert host.setpoint == pytest.approx([0, 0, 10, 0, 0, 0])


def test_a_streamed_pose_is_reached_and_read_back_by_the_encoders():
    p = Plant(None)
    host = Host(p.rig)
    m = CMachine(plant=p).boot()
    m.calibrate_host(host)
    target = np.array([10, -5, 8, 4, -3, 6.0])
    host.mode = Follow(lambda t: target * min_jerk(t / 0.2)[0])
    run = Runner(host, m)
    run.advance(p.t + 0.5)
    # the servos' P droop under the plate's weight: 0.084 mm in z, ≤ 0.003 elsewhere (servo JSON's fit; the same on the Python and
    # the C firmware, measured 12-01): it is the plant's, not the delivery's
    assert np.abs(p.pose() - target).max() < 0.1
    assert np.abs(host.measured() - p.pose()).max() < 0.1
    st = m.status()
    assert np.all(st.now - st.t < 0.02)  # every drive read within the last 20 ms (its reads' rhythm, G474 time)


def test_a_mis_leveled_home_is_tilted_and_reads_home():
    p = Plant(None)
    host = Host(p.rig)
    m = CMachine(plant=p)
    m.level(1.5, -1.0)  # (before it boots: the magnets move with it)
    m.boot().calibrate_host(host)
    Runner(host, m).advance(p.t + 0.3)
    assert p.pose()[3:5] == pytest.approx([1.5, -1.0], abs=0.01)
    assert (
        np.abs(host.measured()).max() < 0.1
    )  # the encoders see home (z: the P droop, 0.081 mm measured 12-01; the rest ≤ 0.001)


def test_the_host_believes_the_setpoint_before_the_exposure(rig_json):
    host = Host(rig_json, belief="command")
    m = CMachine(None)
    for k in range(5):
        host.mode = Hold([0, 0, k, 0, 0, 0])
        host.tick(k * 1e-3, m.status())
    assert host.pose_at(2.5e-3)[2] == 2  # the one in force then
    assert host.pose_at(2e-3)[2] == 1  # a tick at the exposure itself is not yet in force


def test_the_lagged_belief_is_the_default_and_reads_the_setpoint_the_platform_follows_late(rig_json):
    host = Host(rig_json)
    m = CMachine(None)
    for k in range(12):
        host.mode = Hold(np.array([0.0, 0, k, 0, 0, 0]))
        host.tick(k * 1e-3, m.status())
    assert host.belief_kind == "lagged"
    assert host.pose_at(9.5e-3)[2] == 5  # LAG (4 ms) earlier: the tick at 5 ms was in force at 5.5 ms
    assert host.pose_at(9.5e-3, "command")[2] == 9 and host.pose_at(9.5e-3)[2] == host.pose_at(9.5e-3, "lagged")[2]
    with pytest.raises(ValueError, match="one of"):
        host.pose_at(9.5e-3, "encoders")
    with pytest.raises(ValueError, match="one of"):
        Host(rig_json, belief="encoders")


def test_rates_come_from_each_drives_own_reads():
    from host.session.host import Reading
    from host.base.linkvocab import Status

    r = Reading(np.zeros(2), np.zeros(2), np.zeros(2))
    r = r.update(Status(np.array([0.01, 0.0]), np.array([0.1, 0.0])))  # drive 0 read again, drive 1 not
    assert r.qd == pytest.approx([10.0, 0.0])
    r = r.update(Status(np.array([0.01, 0.005]), np.array([0.1, -0.05])))
    assert r.qd == pytest.approx([10.0, -10.0])  # drive 0 kept its rate; drive 1 from its own interval
    assert r.at(0.02) == pytest.approx([0.2, -0.2])


def test_a_held_pose_is_solved_once_and_every_change_is_solved_again(rig_json, monkeypatch):
    host = Host(rig_json)
    m = CMachine(None)
    calls = []
    reach = host.ik.reach
    monkeypatch.setattr(
        host.ik, "reach", lambda pose, prev=None, branch=None: calls.append(pose.copy()) or reach(pose, prev, branch)
    )
    host.mode = Hold([0, 0, 10, 0, 0, 0])
    qs = [host.tick(k * 1e-3, m.status()) for k in range(4)]
    assert len(calls) == 1 and all(np.array_equal(q, qs[0]) for q in qs)
    assert len({id(q) for q in qs}) == 4  # each tick's angles are its own array: a caller may keep them
    assert np.array_equal(qs[0], CrankIK(rig_json).solve(np.array([0, 0, 10, 0, 0, 0.0]), np.zeros(6)))
    host.mode = Hold([0, 0, 11, 0, 0, 0])
    q = host.tick(5e-3, m.status())
    assert len(calls) == 2 and not np.array_equal(q, qs[0])
    host.mode = Hold([0, 0, 200, 0, 0, 0])  # out of reach: refused every tick, never cached
    for k in range(3):
        assert np.array_equal(host.tick(6e-3 + k * 1e-3, m.status()), q) and host.unreachable
    assert len(calls) == 5
    host.mode = Hold([0, 0, 11, 0, 0, 0])  # back to the held pose: solved again (the unreachable try dropped the cache)
    assert np.array_equal(host.tick(1e-2, m.status()), q) and not host.unreachable and len(calls) == 6


def test_the_host_has_one_belief_of_the_plate_the_lagged_one():
    """#1341: the command belief was an ablation, not a mode: no kind to pick on the host, its readers, or the sweep's report."""
    assert not hasattr(host_module, "BELIEFS")
    assert list(inspect.signature(Host.__init__).parameters) == ["self", "rig", "rate"]
    assert list(inspect.signature(Host.pose_at).parameters) == ["self", "t"]
    assert list(inspect.signature(Host.belief).parameters) == ["self", "t"]
    from evals.montecarlo import result

    assert "belief" not in result(0, 0, "", "", [])
