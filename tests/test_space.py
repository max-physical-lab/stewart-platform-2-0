"""The motion space from Python (twin/space.py) is the JS one
(design/space_server.mjs running web/motion)."""

import numpy as np
import pytest

from twin.space import Space, SpaceError


def test_a_walk_stops_at_the_first_violation_and_stays_there():
    s = Space()
    w = s.segment([0, -60, 0, 0, 0, 0])
    assert w.stop and w.stop["type"] in ("clearance", "collision") and "rod_yoke" in w.stop["text"]
    assert -50 < w.pose[1] < -40 and 0 < w.u < 1
    assert np.allclose(s.pose(), w.pose)
    assert s.check(w.pose) is None


def test_check_moves_to_feasible_poses_only():
    s = Space()
    assert s.check([0, 0, 10, 0, 0, 0]) is None
    stop = s.check([0, 0, 0, 25, 0, 0])
    assert stop["type"] == "joint" and stop["joint"] == "R1" and "R1 limit" in stop["text"]
    assert np.allclose(s.pose(), [0, 0, 10, 0, 0, 0])


def test_sessions_carry_their_own_pose():
    a, b = Space(), Space()
    a.segment([0, 0, 20, 0, 0, 0])
    assert np.allclose(b.pose(), 0) and np.allclose(a.pose(), [0, 0, 20, 0, 0, 0])
    a.reset()
    assert np.allclose(a.pose(), 0)


def test_slice_from_home_matches_the_r1_limit():
    r = Space().slice(3, 1)
    assert r["kinematic"]["value"] >= r["scan"]["value"] >= r["certify"]["value"]
    assert 15 < r["certify"]["value"] < 20 and r["certify"]["stop"]["type"] == "joint"


def test_bad_requests_raise():
    s = Space()
    with pytest.raises(SpaceError, match="6 finite numbers"):
        s.srv.request("check", session=s.session, pose=[0, 0])
    with pytest.raises(ValueError):
        Space().segment([0, 0, 0])


def test_a_space_closes_its_session():
    s = Space()
    s.segment([0, 0, 5, 0, 0, 0])
    s.close()
    with pytest.raises(SpaceError, match="session"):
        s.pose()
    s.close()  # idempotent


def test_the_plant_refuses_a_model_not_constrained_for_the_current_space(tmp_path):
    from balance.plant import _constrained
    (tmp_path / "motion_space.json").write_text('{"signature": "abc"}')
    (tmp_path / "m.xml").write_text('<mujoco><custom><text name="motion_space" data="old"/></custom></mujoco>')
    with pytest.raises(RuntimeError, match="npm run space"):
        _constrained(tmp_path / "m.xml")
    (tmp_path / "m.xml").write_text("<mujoco/>")  # `npm run build` alone: no signature at all
    with pytest.raises(RuntimeError, match="npm run space"):
        _constrained(tmp_path / "m.xml")
    (tmp_path / "m.xml").write_text('<mujoco><custom><text name="motion_space" data="abc"/></custom></mujoco>')
    assert _constrained(tmp_path / "m.xml") == "abc"


def test_a_gated_plant_refuses_a_server_computing_another_signature(monkeypatch):
    from twin.space import server
    monkeypatch.setattr(server(), "signature", "other")
    with pytest.raises(RuntimeError, match="npm run space"):
        Plant(None)
