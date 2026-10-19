"""The pitcher in the live session (host/commands.py sim, host/world.py): a
throw is told to every page with the host's predicted arc, kept for pages
that join later, its id in the frames; a preview goes to the page that asked
and changes nothing; a refused one says which action; a throw that misses
falls to the table and is taken out of the world."""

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
