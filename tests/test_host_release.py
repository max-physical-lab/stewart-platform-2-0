"""Acceptance (contact proxies, twin/proxies.py): the live machine let go at a large yaw
falls onto its stops; the host knows where it is all the way down (FK from the encoders,
never lost), and Enable then a move home bring it back."""

import numpy as np

from host.live import Live

YAW = [0, 0, 0, 0, 0, 38.75]  # where streaming yaw stopped live (tests/test_contacts.py)


def _run(s: Live, seconds: float) -> dict:
    s.runner.advance(s.plant.t + seconds)
    s._power()
    return s._frame()


def _rest(s: Live, seconds: float) -> dict:
    for _ in range(round(seconds / 0.05)):
        f = _run(s, 0.05)
        assert f["host"]["lost"] is None, f["host"]["lost"]  # known at every frame
    return f


def test_released_at_a_large_yaw_it_rests_known_and_comes_home(rig_json):
    s = Live(rig_json, lambda m: None, powered=True)
    s._apply({"type": "mode", "mode": "move"})
    s._apply({"type": "move", "target": YAW, "speed": 0.5})
    f = _rest(s, 1.5)
    assert abs(f["sim"]["world"][5] - YAW[5]) < 0.1
    s._apply({"type": "power", "action": "release"})
    f = _rest(s, 2.5)
    world, host = np.array(f["sim"]["world"]), np.array(f["host"]["pose"])
    assert f["host"]["power"]["state"] == "off" and world[2] < -30  # down on its stops
    assert np.abs(world[:3] - host[:3]).max() < 0.2 and np.abs(world[3:] - host[3:]).max() < 0.2
    s._apply({"type": "power", "action": "enable"})
    _rest(s, 0.3)
    s._apply({"type": "mode", "mode": "move"})
    s._apply({"type": "move", "target": s.plant.home.tolist(), "speed": 0.5})
    f = _rest(s, 2.5)
    assert np.abs(np.array(f["sim"]["world"]) - s.plant.home).max() < 0.05  # home, mm and deg
