"""#1693: a motion that faults mid-way ends its client's wait at once, with the fault and where it stopped.

`move` already ends there (its wait ends when the host's mode leaves `move`, and the frames' fault says why);
`park` waited only for the drives to go `off`, which a fault never does, so the client hung to its timeout
renewing its lease all the while. The fault is the emulator's (`fault <leg> trip`: the drive disabled under
load, the board faults it), injected while the park/move is under way on the emu hub.
"""

import asyncio
import threading
import time

import pytest

from host.base.refused import Refused
from host.client.api import Client
from host.served.realmove import Go
from tests.realws import emu_server, rested, run

BOUND_S = 40.0  # s from the fault until the waiting command must have answered
LEG = 1


def _wait_for(pred, timeout: float, what: str) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return
        time.sleep(0.05)
    raise AssertionError(f"{what} did not happen within {timeout:g} s")


def _phased(run_motion, live, started):
    """Run `run_motion(client)` on its own thread; the caller faults the leg once `started()` holds.

    Returns (thread, box): box ends with run_motion's return (`done`) or its exception (`error`), and how later it answered.
    """
    box: dict = {}

    def go() -> None:
        try:
            box["done"] = run_motion()
        except BaseException as e:  # (the test reads whatever it raised)
            box["error"] = e
        box["answered_at"] = time.monotonic()

    thread = threading.Thread(target=go, daemon=True, name="motion-under-test")
    thread.start()
    _wait_for(started, 120.0, "the motion to be under way")
    fault_at = time.monotonic()
    live.session.emulator.command(f"fault {LEG} trip")
    thread.join(BOUND_S)
    assert not thread.is_alive(), f"the command never answered the fault within {BOUND_S:g} s"
    return box, box["answered_at"] - fault_at


def _fault_words(live) -> list[str]:
    fault = live.session.machine.status().fault or ""
    return [w for w in (fault.split(),) for w in w if len(w) > 3][:1] or [fault]


def _park_faults_mid_move(url: str, live) -> None:
    with Client(url, who="parker") as a:
        a.claim()
        assert a.wait_for(rested(), 60.0)
        a.power("enable")
        assert a.wait("on", 30.0)
        box, took = _phased(
            lambda: a.park(speed=0.05),
            live,
            lambda: isinstance(live.session.host.mode, Go) and live.session.host.mode.park,
        )
        err = box.get("error")
        assert isinstance(err, Refused), f"park answered {box.get('done')!r}, not a refusal"
        assert took < BOUND_S
        assert any(w in str(err) for w in _fault_words(live)), f"park's refusal does not say the fault: {err}"
        assert "[" in str(err), f"park's refusal does not say where it stopped: {err}"  # (the pose, as a list)
    # (the client is gone: its page leaves and the lease is free at once, not after a lapse)
    _wait_for(lambda: live.lease.holder is None, 15.0, "the lease to be let go")


def test_park_answered_with_the_fault_when_a_leg_trips_mid_park():
    async def body() -> None:
        async with emu_server(booted=True) as (c, _hub, live):
            await asyncio.to_thread(_park_faults_mid_move, f"http://127.0.0.1:{c.port}", live)

    run(body(), timeout=300)


def _move_faults_mid_move(url: str, live) -> None:
    with Client(url, who="mover") as a:
        a.claim()
        assert a.wait_for(rested(), 60.0)
        a.power("enable")
        assert a.wait("on", 30.0)
        home = [float(x) for x in a.hello()["home"]]
        target = [*home[:2], home[2] + 30.0, *home[3:]]

        def go() -> dict:
            t_cmd = a.frame()["t"]
            return a.finish_move(a.move(target, speed=0.1), target, t_cmd=t_cmd)

        z0 = float(live.session.host.measured()[2])

        def underway() -> bool:
            m = live.session.host.mode
            return isinstance(m, Go) and not m.park and float(live.session.host.measured()[2]) > z0 + 5.0

        box, took = _phased(go, live, underway)
        out = box.get("done")
        assert out is not None, f"the move raised {box.get('error')!r} instead of answering its outcome"
        assert took < BOUND_S
        assert out["outcome"] != "done", out
        assert any(w in str(out.get("why")) for w in _fault_words(live)), (
            f"the move's why does not say the fault: {out}"
        )
        assert len(out["pose"]) == 6  # (where it stopped)


def test_move_answered_with_the_fault_when_a_leg_trips_mid_move():
    async def body() -> None:
        async with emu_server(booted=True) as (c, _hub, live):
            await asyncio.to_thread(_move_faults_mid_move, f"http://127.0.0.1:{c.port}", live)

    run(body(), timeout=300)


def _park_still_parks(url: str, live) -> None:
    with Client(url, who="parker") as a:
        a.claim()
        assert a.wait_for(rested(), 60.0)
        a.power("enable")
        assert a.wait("on", 30.0)
        assert a.park(speed=0.5, dry=True)["dry"] is True  # (planned only, as before)
        box: dict = {}

        def go() -> None:
            try:
                box["done"] = a.park(speed=0.5)
            except BaseException as e:  # (the test reads whatever it raised)
                box["error"] = e

        thread = threading.Thread(target=go, daemon=True, name="park-under-test")
        thread.start()
        thread.join(180.0)
        assert not thread.is_alive(), "a park that runs its course never answered"
        assert "error" not in box, f"a park that runs its course refused: {box['error']!r}"
        assert box["done"]["T"] > 0 and a.frame(fresh=True)["host"]["power"]["state"] == "off"
        # drives off (someone else released half way) under a record that does not say done: not a success
        a.command = lambda *_a, **_k: a.planned.append({"T": 0.0})
        a.finish_move = lambda *_a, **_k: {"outcome": "short", "why": "a Stop", "pose": [0.0] * 6}
        with pytest.raises(Refused, match="a Stop"):
            a.park()


def test_a_park_that_runs_its_course_still_returns_the_plan_once_off():
    async def body() -> None:
        async with emu_server(booted=True) as (c, _hub, live):
            await asyncio.to_thread(_park_still_parks, f"http://127.0.0.1:{c.port}", live)

    run(body(), timeout=300)
