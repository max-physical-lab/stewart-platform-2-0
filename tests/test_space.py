"""The machine's motion space for the host (twin/space.py on space/): walks,
paths, slices and sessions; the plant refuses a model not constrained for
it, and the host's scripts are the scenarios checked in it."""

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


def test_a_path_stops_on_the_segment_that_leaves_the_space():
    s = Space()
    assert s.err == {"e": 1.5, "rho": 150} and s.margin == 1.5
    p = s.certify_path([[0, 0, 20, 0, 0, 0], [0, -60, 20, 0, 0, 0], [0, 0, 0, 0, 0, 0]])
    assert p.index == 1 and 0 < p.u < 1 and p.stop["type"] in ("clearance", "collision")
    assert np.allclose(s.pose(), p.pose) and p.pose[2] == 20
    assert s.certify_path([[0, 0, 0, 0, 0, 0]]).stop is None and s.check([0, 0, 0, 0, 0, 0]) is None
    with pytest.raises(ValueError, match="no poses"):
        s.certify_path(np.zeros((0, 6)))


def test_slice_from_home_matches_the_r1_limit():
    r = Space().slice(3, 1)
    assert r["kinematic"]["value"] >= r["scan"]["value"] >= r["certify"]["value"]
    assert 15 < r["certify"]["value"] < 20 and r["certify"]["stop"]["type"] == "joint"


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
    from balance.plant import _constrained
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
    """host/scripts.py streams its scripts ungated: they must be web/sim/scenarios.js,
    which tests/space.test.mjs walks through the motion space."""
    import json
    import subprocess
    from pathlib import Path

    from host.scripts import SCRIPTS
    js = """import { SCENARIOS } from './web/sim/scenarios.js';
const ts = Array.from({ length: 41 }, (_, i) => i / 40);
console.log(JSON.stringify(Object.fromEntries(Object.entries(SCENARIOS).map(([n, s]) =>
  [n, { label: s.label, duration: s.duration, poses: ts.map((u) => s.trajectory(u * s.duration)) }]))));"""
    root = Path(__file__).resolve().parent.parent
    out = json.loads(subprocess.run(["node", "--input-type=module", "-e", js], cwd=root, check=True,
                                    capture_output=True, text=True).stdout)
    assert set(out) == set(SCRIPTS)
    for name, s in SCRIPTS.items():
        want = out[name]
        assert (s.label, s.duration) == (want["label"], want["duration"]), name
        got = [s.trajectory(u / 40 * s.duration) for u in range(41)]
        assert np.allclose(got, want["poses"], atol=1e-12), name


def test_a_script_runs_about_where_its_move_home_ends():
    """ScriptRun plays the script as offsets from its home plan's end, so the
    host's home (motion_space.json) moves every script with it."""
    from host.plan import Plan
    from host.scripts import SCRIPTS, ScriptRun

    home = np.array([0, 0, 30.0, 0, 0, 0])
    plan = Plan(start=np.zeros(6), end=home, T=0.4, Tmin=0.4, binding=None)
    run = ScriptRun("tilt", plan, t0=1.0)
    assert np.allclose(run.pose(1.2, None), plan(0.2))
    for s in (0.1, 0.5, 0.8, 2.0):
        assert np.allclose(run.pose(1.4 + s, None), home + SCRIPTS["tilt"].trajectory(min(s, 0.8)))
