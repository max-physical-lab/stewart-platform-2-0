"""The live machine works about home (motion_space.json `home`, Plant.home): Balance
and Script runs go there first, certified."""

import json

import numpy as np
import pytest

from balance.plant import ASSETS
from host.live import Live


def _run(s: Live, seconds: float) -> dict:
    s.runner.advance(s.plant.t + seconds)
    s._power()
    return s._frame()


@pytest.fixture(scope="module")
def live(rig_json):
    return Live(rig_json, lambda m: None, powered=True, seed=0)  # booted, on at pose 0


def test_balance_with_a_ball_already_on_the_plate_goes_home_and_catches_it(live):
    live._apply({"type": "sim", "action": "place", "xy": [20, 0]})
    live._apply({"type": "mode", "mode": "balance"})  # the camera sees it during the way home
    f = _run(live, 3.0)
    b = live.plant.ball_state()["pos"]
    assert f["host"]["est"] is not None and np.hypot(*b[:2]) < 5  # caught, at the target
    assert abs(f["host"]["setpoint"][2] - live.plant.home[2]) < 1  # about home


def test_a_balance_frame_carries_the_balls_own_tilt_cap(live):
    if live.mode != "balance":
        live._apply({"type": "mode", "mode": "balance"})
    assert _run(live, 0.05)["host"]["tiltMax"] == min(12, live.plant.tilt_cap) == live.spec.tilt_max
    golf = live.spec.tilt_max
    live._apply({"type": "sim", "action": "kind", "kind": "pingpong"})  # rebuilt with the other ball
    if live.mode != "balance":
        live._apply({"type": "mode", "mode": "balance"})
    cap = _run(live, 0.05)["host"]["tiltMax"]
    assert cap == min(12, live.plant.tilt_cap) == live.spec.tilt_max  # each ball's own record, under the spec's 12°
    rec = json.loads((ASSETS / "motion_space.json").read_text())["home"]["balance"]["balls"]
    assert live.plant.tilt_cap == rec["pingpong"]["cap"] and golf == min(12, rec["golf"]["cap"])  # each its own, unclamped


def test_one_home_a_mode_change_moves_nothing(rig_json):
    """Balance → Stream → Move → Balance → Stream as the control page drives them
    (web/control/main.js, sync.js adopter): entering a slider mode sends no target,
    the page adopts the frame's host.target and streams that. hello's home is
    motion_space.json's, and every mode rests there: no mode has a home of its own."""
    s = Live(rig_json, lambda m: None, powered=True, seed=0)  # booted, on at pose 0
    home = np.array(json.loads((ASSETS / "motion_space.json").read_text())["home"]["pose"], float)
    assert s.hello()["home"] == home.tolist() and np.any(home != 0)  # the rest pose, not pose 0
    s._apply({"type": "mode", "mode": "balance"})
    _run(s, 1.5)  # the way home, then balancing about it (no ball: level)
    for mode in ("stream", "move", "balance", "stream"):
        s._apply({"type": "mode", "mode": mode})
        f = _run(s, 0.02)
        if mode != "balance":
            assert np.allclose(f["host"]["target"], home, atol=0.05), (mode, f["host"]["target"])  # what the page adopts
        if mode == "stream":
            s._apply({"type": "stream", "pose": f["host"]["target"]})
        f = _run(s, 0.5)
        for k in ("setpoint", "pose"):
            assert np.allclose(f["host"][k], home, atol=0.05), (mode, k, f["host"][k])
