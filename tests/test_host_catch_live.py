"""Catch mode in the live session (host/live.py, host/catch.py): home, up to wait, a drop caught and balanced."""

from functools import lru_cache, partial

import numpy as np
import pytest

from catching.machine import wait_z
from host.live import Live
from tests.session import drive


@pytest.fixture(scope="module")
def live(rig_json):
    return Live(rig_json, [].append, powered=True, seed=0)  # booted, on at pose 0


@pytest.mark.parametrize("why", ["no home.heave", "z_wait 999"])
def test_a_catch_that_cannot_be_built_is_refused_to_its_page_and_changes_nothing(live, monkeypatch, why):
    """Catch() raises (an old motion_space.json without home.heave; a CatchSpec waiting outside the
    plans' range): the mode command is answered with the reason, the session and its mode go on
    (host/commands.py run)."""
    import catching.machine
    import host.automodes
    from host.catch import Catch, CatchSpec

    if why == "no home.heave":
        rig, space = catching.machine.assets()
        old = {**space, "home": {k: v for k, v in space["home"].items() if k != "heave"}}
        monkeypatch.setattr(catching.machine, "assets", lru_cache(lambda: (rig, old)))
    else:
        monkeypatch.setattr(host.automodes, "Catch", partial(Catch, spec=CatchSpec(z_wait=999.0)))
    said: list = []
    monkeypatch.setattr(live, "emit", said.append)
    mode, policy = live.mode, live.host.mode
    live._run_command("p", {"type": "mode", "mode": "catch"})
    assert [m["type"] for m in said] == ["refused"] and said[0]["to"] == "p" and said[0]["re"] == "mode"
    assert ("no home.heave" if why == "no home.heave" else "waits at z 999.0: outside the plans' range") \
        in said[0]["message"]
    assert live.mode == mode and live.host.mode is policy


def test_catch_waits_catches_a_drop_hands_it_to_balance_and_waits_again(live):
    live._apply({"type": "mode", "mode": "stream"})
    live._apply({"type": "stream", "pose": [20, -10, 5, 0, 2, 0]})
    drive(live, 0.6)  # off center, tilted: the way home ends ~1e-5 short of it
    live._apply({"type": "mode", "mode": "catch"})
    assert drive(live, 0.0)["host"]["catch"]["phase"] == "approaching"
    f = drive(live, 1.5)  # home, then up to the wait pose
    wait = np.array(live.plant.home, float)
    wait[2] = wait_z()
    assert f["host"]["catch"]["phase"] == "waiting" and np.allclose(f["host"]["setpoint"], wait, atol=1e-6)
    assert f["host"]["cam"] is not None and f["host"]["est"] is None  # the camera reads; nothing on the plate
    live._apply({"type": "sim", "action": "drop", "xy": [30, -20], "height": 30, "v": [50, 0]})
    phases = {drive(live, 0.02)["host"]["catch"]["phase"] for _ in range(15)}
    assert "planned" in phases
    f = drive(live, 2.5)
    assert f["host"]["catch"] == {"phase": "balancing", "handed": pytest.approx(f["host"]["catch"]["handed"]),
                                  "caught": 1, "zWait": wait_z()}
    assert f["host"]["est"] is not None and np.allclose(f["host"]["setpoint"][:3], live.plant.home[:3], atol=0.5)
    assert np.hypot(*live.plant.ball_state()["pos"][:2]) < 5  # balanced near the center
    live._apply({"type": "sim", "action": "remove"})
    f = drive(live, 2.5)  # forgotten, levelled, back up
    assert f["host"]["catch"]["phase"] == "waiting" and f["host"]["catch"]["caught"] == 1
    assert np.allclose(f["host"]["setpoint"], wait, atol=1e-6)
