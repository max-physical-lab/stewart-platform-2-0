"""Catch mode in the live session (host/live.py, host/catch.py): home, up to wait, a drop caught and balanced."""

import numpy as np
import pytest

from host.catch import CatchSpec
from host.live import Live


@pytest.fixture(scope="module")
def live(rig_json):
    return Live(rig_json, [].append, powered=True, seed=0)  # booted, on at pose 0


def _run(live: Live, seconds: float) -> dict:
    live.runner.advance(live.plant.t + seconds)
    live._power()
    return live._frame()


def test_catch_waits_catches_a_drop_hands_it_to_balance_and_waits_again(live):
    live._apply({"type": "mode", "mode": "stream"})
    live._apply({"type": "stream", "pose": [20, -10, 5, 0, 2, 0]})
    _run(live, 0.6)  # off center, tilted: the way home ends ~1e-5 short of it
    live._apply({"type": "mode", "mode": "catch"})
    assert _run(live, 0.0)["host"]["catch"]["phase"] == "approaching"
    f = _run(live, 1.5)  # home, then up to the wait pose
    wait = np.array(live.plant.home, float)
    wait[2] = CatchSpec().z_wait
    assert f["host"]["catch"]["phase"] == "waiting" and np.allclose(f["host"]["setpoint"], wait, atol=1e-6)
    assert f["host"]["cam"] is not None and f["host"]["est"] is None  # the camera reads; nothing on the plate
    live._apply({"type": "sim", "action": "drop", "xy": [30, -20], "height": 30, "v": [50, 0]})
    phases = {_run(live, 0.02)["host"]["catch"]["phase"] for _ in range(15)}
    assert "planned" in phases
    f = _run(live, 2.5)
    assert f["host"]["catch"] == {"phase": "balancing", "handed": pytest.approx(f["host"]["catch"]["handed"]),
                                  "caught": 1}
    assert f["host"]["est"] is not None and np.allclose(f["host"]["setpoint"][:3], live.plant.home[:3], atol=0.5)
    assert np.hypot(*live.plant.ball_state()["pos"][:2]) < 5  # balanced near the center
    live._apply({"type": "sim", "action": "remove"})
    f = _run(live, 2.5)  # forgotten, levelled, back up
    assert f["host"]["catch"]["phase"] == "waiting" and f["host"]["catch"]["caught"] == 1
    assert np.allclose(f["host"]["setpoint"], wait, atol=1e-6)
