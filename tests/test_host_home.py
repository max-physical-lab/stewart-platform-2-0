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
    """The host's half of one home (the page's: tests/control_pose.test.mjs,
    control_sync.test.mjs): hello's home is motion_space.json's, Balance rests
    there, and entering Stream or Move with no target sent holds where the host
    is and reports it as host.target (what the page adopts), exactly; a Move
    from there and back ends at home again."""
    s = Live(rig_json, lambda m: None, powered=True, seed=0)  # booted, on at pose 0
    home = np.array(json.loads((ASSETS / "motion_space.json").read_text())["home"]["pose"], float)
    assert s.hello()["home"] == home.tolist() and np.any(home != 0)  # the rest pose, not pose 0
    ext = json.loads((ASSETS / "motion_space.json").read_text())["extents"]
    assert s.hello()["space"] == [[e["min"] for e in ext], [e["max"] for e in ext]]  # the sliders' tracks: the reach
    s._apply({"type": "mode", "mode": "balance"})
    _run(s, 1.5)  # the way home, then balancing about it (no ball: level)
    up = home + [0, 0, 10, 0, 0, 0]
    for mode, target in (("stream", None), ("move", up), ("move", home), ("balance", None), ("stream", None)):
        if s.mode != mode:
            s._apply({"type": "mode", "mode": mode})
            f = _run(s, 0.02)
            if mode != "balance":
                assert np.array_equal(f["host"]["target"], home), (mode, f["host"]["target"])  # held: what the page adopts
        if target is not None:
            s._apply({"type": "move", "target": target.tolist(), "speed": 0.5})
        f = _run(s, 1.0)
        want = home if target is None else target
        assert np.allclose(f["host"]["setpoint"], want, atol=1e-6), (mode, f["host"]["setpoint"])
        assert np.allclose(f["host"]["pose"], want, atol=0.05), (mode, f["host"]["pose"])  # sag 0.014 mm
