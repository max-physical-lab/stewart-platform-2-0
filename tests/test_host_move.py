"""Move mode on the live session (host/live.py, host/motion.py): Go from every state the
control page can be in, and what the host says when it refuses."""

import numpy as np
import pytest

from host.live import Live


def _run(s: Live, seconds: float) -> dict:
    s.runner.advance(s.plant.t + seconds)
    s._power()
    return s._frame()


def test_go_at_once_after_switching_to_move_runs_its_plan_not_a_step(rig_json):
    # Motion's clock was the last tick it drove (0 here: it had never been the host's mode); the plan
    # started then, so the first tick was past its end: the setpoint stepped to the target (0.18 s plan
    # over in < 0.1 s, the platform 0.8 mm off sideways)
    s = Live(rig_json, (out := []).append, powered=True, seed=0)
    _run(s, 0.3)
    s._apply({"type": "mode", "mode": "move"})
    s._apply({"type": "move", "target": s.plant.home.tolist(), "speed": 1}, page=1)  # before any tick in Move
    T = next(m["T"] for m in out if m["type"] == "planned")
    f = _run(s, T / 2)
    assert f["host"]["move"] is not None and 0.3 < f["host"]["move"]["progress"] < 0.7
    assert 5 < f["host"]["setpoint"][2] < 25  # mid-way up, not at home
    f = _run(s, T)
    assert f["host"]["move"] is None and np.abs(np.array(f["sim"]["world"]) - s.plant.home).max() < 0.05


def test_go_while_a_move_runs_is_refused_and_the_move_goes_on(rig_json):
    s = Live(rig_json, lambda m: None, powered=True, seed=0)
    s._apply({"type": "mode", "mode": "move"})
    s._apply({"type": "move", "target": s.plant.home.tolist(), "speed": 0.3})
    _run(s, 0.05)
    with pytest.raises(ValueError, match="still moving"):
        s._apply({"type": "move", "target": (s.plant.home + [5, 0, 0, 0, 0, 0]).tolist(), "speed": 1})
    f = _run(s, 2.0)
    assert np.abs(np.array(f["sim"]["world"]) - s.plant.home).max() < 0.05
    s._apply({"type": "move", "target": s.plant.home.tolist(), "speed": 1})  # Go again there: nothing to do
    assert s.motion.plan.T == 0
