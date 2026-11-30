"""Move mode on the live session (host/live.py, host/motion.py): Go from every state the
control page can be in, and what the host says when it refuses."""

import numpy as np
import pytest

from host.live import Live
from tests.session import drive
from tests.built import SAG_TOL, held


def test_go_at_once_after_switching_to_move_runs_its_plan_not_a_step(rig_json):
    # Motion's clock was the last tick it drove (0 here: it had never been the host's mode); the plan
    # started then, so the first tick was past its end: the setpoint stepped to the target (0.18 s plan
    # over in < 0.1 s, the platform 0.8 mm off sideways)
    s = Live(rig_json, (out := []).append, powered=True, seed=0)
    drive(s, 0.3)
    s._apply({"type": "mode", "mode": "move"})
    s._apply({"type": "move", "target": s.plant.home.tolist(), "speed": 1}, page=1)  # before any tick in Move
    T = next(m["T"] for m in out if m["type"] == "planned")
    f = drive(s, T / 2)
    assert f["host"]["move"] is not None and 0.3 < f["host"]["move"]["progress"] < 0.7
    assert 5 < f["host"]["setpoint"][2] < 25  # mid-way up, not at home
    f = drive(s, T)
    assert f["host"]["move"] is None and np.abs(np.array(f["base"]["pose"]) - held(s.plant.home)).max() < SAG_TOL


def test_go_while_a_move_runs_is_refused_and_the_move_goes_on(rig_json):
    s = Live(rig_json, lambda m: None, powered=True, seed=0)
    s._apply({"type": "mode", "mode": "move"})
    s._apply({"type": "move", "target": s.plant.home.tolist(), "speed": 0.3})
    drive(s, 0.05)
    with pytest.raises(ValueError, match="still moving"):
        s._apply({"type": "move", "target": (s.plant.home + [5, 0, 0, 0, 0, 0]).tolist(), "speed": 1})
    f = drive(s, 2.0)
    assert np.abs(np.array(f["base"]["pose"]) - held(s.plant.home)).max() < SAG_TOL
    s._apply({"type": "move", "target": s.plant.home.tolist(), "speed": 1})  # Go again there: nothing to do
    assert s.motion.plan is not None and s.motion.plan.T == 0


def test_move_without_mode_switch_enters_move(rig_json):
    """Modeless (04 P1.4): a Go from Idle enters Move first (at once: Move does not home), then runs."""
    s = Live(rig_json, (out := []).append, powered=True, seed=0)
    drive(s, 0.3)
    assert s.mode == "idle"
    s._apply({"type": "move", "target": s.plant.home.tolist(), "speed": 1}, page=1)
    assert s.mode == "move" and s.motion.plan is not None
    p = next(m for m in out if m["type"] == "planned")
    assert "dry" not in p or p["dry"] is False


def test_sim_dry_move_plans_and_drives_nothing(rig_json):
    s = Live(rig_json, (out := []).append, powered=True, seed=0)
    drive(s, 0.3)
    before = s.host.setpoint.copy()
    s._apply({"type": "move", "target": s.plant.home.tolist(), "speed": 0.5, "dry": True}, page=1)
    p = next(m for m in out if m["type"] == "planned")
    assert p["dry"] is True and p["to"] == 1 and abs(p["T"] - p["Tmin"] / 0.5) < 1e-6
    assert s.mode == "idle" and s.motion.plan is None
    drive(s, 0.2)
    assert np.allclose(s.host.setpoint, before)
