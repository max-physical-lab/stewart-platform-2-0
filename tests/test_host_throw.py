"""The pitcher in the live session (host/commands.py sim, host/world.py): a
throw is told to every page with the host's predicted arc, kept for pages
that join later, its id in the frames; a preview goes to the page that asked
and changes nothing; a refused one says which action; a throw that misses
falls to the table and is taken out of the world; Balance catches one of
its verified drops and reports its camera."""

import numpy as np
import pytest

from host import world
from host.commands import run
from host.live import Live


@pytest.fixture(scope="module")
def live(rig_json):
    s = Live(rig_json, (out := []).append, powered=True, seed=0)
    s.out = out
    return s


def _run(live: Live, seconds: float) -> dict:
    live.runner.advance(live.plant.t + seconds)
    live._power()
    return live._frame()


def test_a_throw_is_told_to_every_page_and_a_preview_to_its_own(live):
    live.out.clear()
    live._apply({"type": "sim", "action": "preview", "aim": [0, 0], "height": 800, "distance": 1500, "elevation": 10},
                page=3)
    (pre,) = live.out
    assert pre["type"] == "preview" and pre["to"] == 3 and pre["throw"]["landing"]["onPlate"] and "id" not in pre["throw"]
    live._apply({"type": "sim", "action": "drop", "xy": [50, 40], "height": 60, "v": [150, 0]})  # beyond DROP: thrown
    (t,) = [m for m in live.out if m["type"] == "throw"]
    assert not t["throw"]["verified"] and t["throw"]["id"] == live.throw["id"] and t["throw"]["kind"] == live.ball
    assert live.hello()["sim"]["throw"] == t["throw"] and _run(live, 0.01)["sim"]["throw"] == t["throw"]["id"]
    live._apply({"type": "sim", "action": "throw", "p": [3000, 0, 400], "v": [0, 0, 0]})  # misses: falls to the table
    fell = []
    for _ in range(120):  # 0.4 m above the plate top, the table ~0.27 m below it: ~0.37 s; looked at as the session does
        _run(live, 0.005)
        if world.fell(live.plant):
            fell.append(live.plant.t)
            break
    assert fell and 0.3 < fell[0] - live.throw["t"] < 0.4 and not live.plant.placed


@pytest.mark.parametrize("aim", [{"xy": [0, 0], "height": 25}, {"xy": [0, 0], "height": "25", "v": [0, 0]},
                                 {"xy": [0, float("nan")], "height": 25, "v": [0, 0]}, {"xy": [0, 0, 0], "height": 25, "v": [0, 0]},
                                 {"xy": [0, 0], "height": True, "v": [0, 0]}])
def test_a_drop_that_is_not_one_is_refused(live, aim):  # one beyond Balance's verified drops goes (above)
    with pytest.raises(ValueError):
        live._apply({"type": "sim", "action": "drop", **aim})


def test_a_refused_throw_says_which_action(live):
    live.out.clear()
    run(live, 4, {"type": "sim", "action": "preview", "aim": [0, 0], "height": 100, "distance": 8000, "speed": 2000})
    (r,) = live.out
    assert r["type"] == "refused" and r["re"] == "sim" and r["action"] == "preview" and "out of reach" in r["message"]
    before = live.plant.d.qpos.copy()
    run(live, 4, {"type": "sim", "action": "throw", "p": [0, 0, 1e6], "v": [0, 0, 0]})
    assert live.out[-1]["action"] == "throw" and (live.plant.d.qpos == before).all()


def test_balance_catches_an_aimed_drop_and_reports_its_camera(live):
    h = live.hello()
    assert h["sim"]["drop"] == {"r_mm": 60.0, "height_mm": [10.0, 40.0], "v_max_mm_s": pytest.approx(141.42, abs=0.01)}
    assert h["balance"]["tiltMax"] == min(12, live.plant.tilt_cap) and h["sim"]["landed_mm"] > 0 and h["sim"]["dwell"] > 0 and h["home"][2] > 0
    live._apply({"type": "mode", "mode": "balance"})
    live._power()  # as the session loop does after each chunk
    assert live._frame()["host"]["cam"] is None  # no frame yet (not stepped: one may land on any step)
    for _ in range(40):  # home first, from wherever the module's session was left (roll 10° takes > 0.8 s)
        if np.allclose(_run(live, 0.2)["host"]["setpoint"], live.plant.home, atol=1e-3):
            break
    assert np.allclose(live.host.setpoint, live.plant.home, atol=1e-3)  # moved home, balancing
    live._apply({"type": "sim", "action": "drop", "xy": [30, 20], "height": 25, "v": [50, -50]})
    b = live.plant.ball_state()
    assert np.allclose(b["pos"], [30, 20, 25], atol=0.5) and np.allclose(b["world_vel"][:2], [50, -50])
    f = _run(live, 2.5)
    assert f["sim"]["ball"] is not None and f["host"]["est"] is not None
    cam = f["host"]["cam"]
    assert f["host"]["t"] - cam["t"] < 0.05 and len(cam["px"]) == 2  # seen, a frame ago
    b = live.plant.ball_state()["pos"]
    assert np.hypot(*b[:2]) < 5 and abs(b[2]) < 0.5  # on the plate, near the center
    live._apply({"type": "sim", "action": "remove"})
    assert _run(live, 0.01)["sim"]["ball"] is None
    assert _run(live, 0.3)["host"]["est"] is not None  # not seen for a moment: still believed
    f = _run(live, 0.3)
    assert f["host"]["est"] is None and f["host"]["cam"]["px"] is None  # forgotten after 0.5 s unseen
    assert np.abs(_run(live, 1.5)["host"]["setpoint"][3:5]).max() < 1e-6  # nothing to balance: level
    live._apply({"type": "mode", "mode": "stream"})
    assert "cam" not in _run(live, 0.0)["host"]  # only Balance has a camera to report


def test_the_dice_drop_one_of_balances_verified_drops_with_its_sideways_speed(live):
    from balance.scenarios import DROP, DROP_V
    rolled = []
    for _ in range(12):
        live.out.clear()
        live._apply({"type": "sim", "action": "drop", "roll": "verified"})
        (t,) = [m for m in live.out if m["type"] == "throw"]
        rolled.append(t["throw"])
    assert all(r["verified"] for r in rolled)  # every one inside the square the Monte Carlo verified
    speeds = [r["speed"] for r in rolled]
    assert max(speeds) > 0.3 * DROP_V and max(speeds) <= DROP_V * np.sqrt(2) + 0.1  # sideways speed, not v = 0
    assert len(set(speeds)) == len(speeds) and DROP["v"] == pytest.approx(DROP_V * np.sqrt(2))
