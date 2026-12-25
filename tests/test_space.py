"""The machine's motion space for the host (space/runtime.py on space/): walks,
paths, slices and sessions; the plant refuses a model not constrained for
it, and the host's scripts are the scenarios checked in it."""

from types import SimpleNamespace

import numpy as np
import pytest

from space.runtime import Space, SpaceError
from space.scene import home_pose


def test_a_walk_stops_at_the_first_violation_and_stays_there():
    s = Space()
    w = s.segment([0, -80, 0, 0, 0, 0])  # (the 108.6 mm crank: -60 is inside the space now)
    assert w.stop and w.stop["type"] in ("clearance", "collision") and "rod_yoke" in str(w.stop["text"])
    assert -80 < w.pose[1] < -62 and 0 < w.u < 1  # -71.2 with the meshes' slack (space/collide.py SLACK)
    assert np.allclose(s.pose(), w.pose)
    assert s.check(w.pose) is None


def test_check_moves_to_feasible_poses_only():
    s = Space()
    assert s.check([0, 0, 10, 0, 0, 0]) is None
    stop = s.check([0, 0, 0, 30, 0, 0])  # past the R1 limit (roll 25.8 from home: the slice below)
    assert stop is not None
    assert stop["type"] == "joint" and stop["joint"] == "R1" and "R1 limit" in str(stop["text"])
    assert np.allclose(s.pose(), [0, 0, 10, 0, 0, 0])


def test_sessions_carry_their_own_pose():
    a, b = Space(), Space()
    a.segment([0, 0, 20, 0, 0, 0])
    assert np.allclose(b.pose(), 0) and np.allclose(a.pose(), [0, 0, 20, 0, 0, 0])
    a.reset()
    assert np.allclose(a.pose(), 0)


def test_a_path_stops_on_the_segment_that_leaves_the_space():
    s = Space()
    assert s.err == {"e": 1.5, "rho": 150} and s.margin == 1.5
    p = s.certify_path([[0, 0, 20, 0, 0, 0], [0, -80, 20, 0, 0, 0], [0, 0, 0, 0, 0, 0]])
    assert p.stop is not None
    assert p.index == 1 and 0 < p.u < 1 and p.stop["type"] in ("clearance", "collision")
    assert np.allclose(s.pose(), p.pose) and p.pose[2] == 20
    assert s.certify_path([[0, 0, 0, 0, 0, 0]]).stop is None and s.check([0, 0, 0, 0, 0, 0]) is None
    with pytest.raises(ValueError, match="no poses"):
        s.certify_path(np.zeros((0, 6)))


def test_slice_from_home_matches_the_r1_limit():
    r = Space().slice(3, 1)
    assert r["kinematic"]["value"] >= r["scan"]["value"] >= r["certify"]["value"]
    stop = r["certify"]["stop"]
    assert 22 < r["certify"]["value"] < 30 and stop is not None and stop["type"] == "joint"  # 25.8 (the 108.6 mm crank)


def test_bad_requests_raise():
    s = Space()
    with pytest.raises(ValueError, match="6 finite coordinates"):
        s.check([0, 0])
    with pytest.raises(ValueError, match="6 finite coordinates"):
        s.segment([0, 0, 0, 0, 0, np.nan])
    with pytest.raises(ValueError, match="axis 0..5"):
        s.slice(6, 1)


def test_spaces_share_one_engine_and_its_signature():
    import json

    from space.scene import ASSETS

    a, b = Space(), Space()
    assert a.srv is b.srv
    assert a.signature == json.loads((ASSETS / "motion_space.json").read_text())["signature"]
    assert np.allclose(a.crank_deg(), b.crank_deg())  # both at zero


def test_a_space_closes_its_session():
    s = Space()
    s.segment([0, 0, 5, 0, 0, 0])
    s.close()
    with pytest.raises(SpaceError, match="session"):
        s.pose()
    s.close()  # idempotent


def test_the_plant_refuses_a_model_not_constrained_for_the_current_space(tmp_path):
    from source.assetsfresh import constrained as _constrained

    (tmp_path / "motion_space.json").write_text('{"signature": "abc", "home": {"pose": [0, 0, 30, 0, 0, 0]}}')
    (tmp_path / "m.xml").write_text('<mujoco><custom><text name="motion_space" data="old"/></custom></mujoco>')
    with pytest.raises(RuntimeError, match="npm run space"):
        _constrained(tmp_path / "m.xml")
    (tmp_path / "m.xml").write_text("<mujoco/>")  # `npm run build` alone: no signature at all
    with pytest.raises(RuntimeError, match="npm run space"):
        _constrained(tmp_path / "m.xml")
    (tmp_path / "m.xml").write_text('<mujoco><custom><text name="motion_space" data="abc"/></custom></mujoco>')
    sig, home, envelope = _constrained(tmp_path / "m.xml")
    assert sig == "abc" and home.tolist() == [0, 0, 30, 0, 0, 0] and envelope is None  # home with it, no caps yet


def test_the_host_scripts_are_the_scenarios_the_space_was_checked_on():
    """host/session/scenarios.py's scripts are the deleted JS twin's scenarios (frozen: tests/jsfixture.py;
    tests/test_space_assets.py walks them through the motion space)."""
    from host.session.scenarios import SCENARIOS
    from tests import jsfixture

    out = jsfixture.load("scenarios", samples=41)
    assert set(out) == set(SCENARIOS)
    for name, s in SCENARIOS.items():
        want = out[name]
        assert (s.label, s.duration) == (want["label"], want["duration"]), name
        got = [s.trajectory(u / 40 * s.duration) for u in range(41)]
        assert np.allclose(got, want["poses"], atol=1e-12), name


def test_a_script_runs_about_where_its_move_home_ends():
    """ScriptRun plays the script as offsets from its home plan's end, so the
    host's home (motion_space JSON) moves every script with it."""
    from host.rules.plan import Plan
    from host.session.scenarios import SCENARIOS
    from host.session.scriptrun import ScriptRun

    home = home_pose()
    plan = Plan(start=np.zeros(6), end=home, T=0.4, Tmin=0.4, binding=None)
    run, still = ScriptRun("tilt", plan, t0=1.0), SimpleNamespace(setpoint=np.zeros(6))
    asked = {k: run.pose(k / 100, still) for k in range(100, 341)}  # (as the host's loop asks)
    assert np.allclose(asked[120], plan(0.2))
    for s in (0.1, 0.5, 0.8, 2.0):
        assert np.allclose(asked[140 + round(100 * s)], home + SCENARIOS["tilt"].trajectory(min(s, 0.8)))
