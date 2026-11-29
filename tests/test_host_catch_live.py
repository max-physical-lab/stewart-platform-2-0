"""Catch mode in the live session (host/live.py, host/catch.py): home, up to wait, a drop caught and balanced."""

from functools import lru_cache, partial

import numpy as np
import pytest

import host.automodes
from catching.machine import wait_z
from host.live import Live
from tests.session import drive


@pytest.fixture(scope="module")
def live(rig_json):
    with pytest.MonkeyPatch.context() as mp:  # the plans in the worker, applied at once: no wall clock in the session
        mp.setattr(host.automodes, "PLANNER", "proc")
        yield Live(rig_json, [].append, powered=True, seed=0)  # booted, on at pose 0


@pytest.fixture(autouse=True)
def empty_plate(live):
    """Every test starts with no ball (the session is the module's: a test that ends balancing one left it for the
    next, which then saw Catch hand it to Balance before its own drop)."""
    live._apply({"type": "sim", "action": "remove"})


@pytest.mark.parametrize("why", ["no home.heave", "z_wait 999"])
def test_a_catch_that_cannot_be_built_is_refused_to_its_page_and_changes_nothing(live, monkeypatch, why):
    """Catch() raises (an old motion_space.json without home.heave; a CatchSpec waiting outside the
    plans' range): the mode command is answered with the reason, the session and its mode go on
    (host/commands.py run)."""
    import catching.machine
    import host.automodes
    from host.catch import CatchSpec

    if why == "no home.heave":
        rig, space = catching.machine.assets()
        old = {**space, "home": {k: v for k, v in space["home"].items() if k != "heave"}}
        monkeypatch.setattr(catching.machine, "assets", lru_cache(lambda: (rig, old)))
    else:
        monkeypatch.setattr(host.automodes, "LiveCatch", partial(host.automodes.LiveCatch, spec=CatchSpec(z_wait=999.0)))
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
    live._apply({"type": "stream", "target": [20, -10, 5, 0, 2, 0]})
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


THROW = {"type": "sim", "action": "throw", "aim": [0, 0], "height": 300, "azimuth": 0, "distance": 0}


def _first_contact(live, horizon: float = 2.0) -> tuple[float, str]:
    """(closing speed mm/s, Catch's phase just before) of the ball's next first contact with the plate."""
    p, prev = live.plant, None
    end = p.t + horizon
    while p.t < end:
        phase = drive(live, 0.001)["host"]["catch"]["phase"]
        b = p.ball_state() if p.placed else None
        if b is not None and prev is not None and prev[0] > 0.3 >= b["pos"][2]:
            return -prev[1], prev[2]
        prev = None if b is None else (b["pos"][2], b["vel"][2], phase)
    raise AssertionError("no contact")


def test_a_throw_with_a_ball_on_the_plate_is_caught_like_one_onto_an_empty_plate(live):
    """A new throw while Balance holds the last ball: Catch takes it from its flight (host/catch.py
    INCOMING_MM), so its first contact is planned and cushioned as from the wait pose (it used to
    land on a plate that only balanced, then bounce high)."""
    live._apply({"type": "mode", "mode": "catch"})
    drive(live, 1.5)
    live._apply(THROW)
    v_empty, phase = _first_contact(live)
    assert phase in ("planned", "watching", "seated")
    f = drive(live, 2.5)
    assert f["host"]["catch"]["phase"] == "balancing" and live.plant.ball_state()["pos"][2] < 0.5  # on the plate
    live._apply(THROW)
    v_again, phase = _first_contact(live)
    assert phase != "balancing" and v_again < 1.25 * v_empty + 100.0, (v_again, v_empty)
