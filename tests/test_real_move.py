"""host/served/realmove.py: Go on the served (emulated) machine through the ws and the lease: refused cold and out of range, a dry plan that
drives nothing, then a move that runs to a Hold at its target, also when its page leaves mid-way (the Z-move page is retired with the
legs daemon), a Go pressed while a stop-script's hold still settles, and park (host/served/realpark.py)."""

import asyncio
import json
import threading
from types import SimpleNamespace

import aiohttp
import numpy as np
import pytest

from host.base.linkvocab import LinkError
from host.base.rigdata import PARK_POSE
from host.served import realpark, realsession
from host.served.realmove import Go
from host.session.host import Hold
from host.cal.calibrate import HOME

from tests.realws import claimed_ws, emu_server, enable_on, frame_where, loaded, next_msg, run, until
from tests.livestub import host_stub, real_live, session_stub


def _move(z, **kw):
    return {"type": "move", "target": [0, 0, z, 0, 0, 0], "speed": 1.0, **kw}


def test_move_is_refused_cold_and_out_of_range_then_a_dry_plan_drives_nothing_and_a_go_runs_to_a_hold():
    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            a, me = await claimed_ws(c, hub)
            z0 = float(HOME[2])
            await a.send_str(json.dumps(_move(z0 + 4)))
            assert "Enable it first" in (await next_msg(a, "refused", re="move"))["message"]
            await enable_on(a, live, 30)
            for bad in (0, 1.5, "fast", True):
                await a.send_str(json.dumps(_move(z0 + 4, speed=bad)))
                assert "speed" in (await next_msg(a, "refused", re="move"))["message"]
            await a.send_str(json.dumps({"type": "move", "target": [0, 0, 1e6, 0, 0, 0], "speed": 1}))
            assert "motion space" in (await next_msg(a, "refused", re="move", timeout=90))["message"]
            held = (
                live.session.host.setpoint.copy()
            )  # where the machine holds once on (Enable holds where it stands), before any plan
            await a.send_str(json.dumps(_move(z0 + 4, dry=True)))
            p = await next_msg(a, "planned", timeout=90)
            assert p["dry"] is True and p["Tmin"] > 0 and p["T"] == p["Tmin"]
            assert live.session.mode == "idle" and np.allclose(
                live.session.host.setpoint, held, atol=1e-6
            )  # nothing was driven
            await a.send_str(json.dumps(_move(z0 + 4, speed=0.5)))
            p = await next_msg(a, "planned", timeout=90)
            assert p["dry"] is False and p["T"] == np.float64(p["Tmin"] / 0.5) or abs(p["T"] - 2 * p["Tmin"]) < 1e-6
            f = await next_msg(a, "frame", timeout=60, mode="move")
            assert f["host"]["move"]["T"] == p["T"]
            await a.send_str(json.dumps(_move(z0 + 8)))
            assert "still moving" in (await next_msg(a, "refused", re="move"))["message"]
            await until(
                lambda: isinstance(live.session.host.mode, Hold) and live.started_by is None, 120
            )  # it ran its length: held, by the watchdog
            assert live.session.mode == "move"  # still Move, the move over
            f = await frame_where(a, lambda m: m.get("mode") == "move" and m["host"]["move"] is None)
            assert f["board"]["state"] == "on"  # it only holds: the board does not say `running move` (#1086)
            assert abs(live.session.host.setpoint[2] - (z0 + 4)) < 0.05
            await a.close()

    run(go(), 300)


def test_a_move_whose_page_leaves_runs_to_its_end_and_holds_there():
    """On the real machine (11-30): the CLI sends a move and leaves with its reply. Held mid-way, the setpoint's speed dropped to 0 in one
    tick (30,394 deg/s² commanded: the acceleration guard stopped the machine and the host died). A certified move ends at rest: it runs to its end."""

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            a, me = await claimed_ws(c, hub)
            z0 = float(HOME[2])
            await enable_on(a, live, 30)
            await a.send_str(json.dumps(_move(z0 + 6, speed=0.3)))
            p = await next_msg(a, "planned", timeout=90)
            assert p["dry"] is False and p["T"] > 0.2
            await a.close()  # the page leaves at once: the lease is free while the move runs
            await until(lambda: hub.lease.holder is None, 10)
            assert not isinstance(live.session.host.mode, Hold)  # still running, not held mid-way
            await until(lambda: isinstance(live.session.host.mode, Hold) and live.started_by is None, 60)
            assert abs(live.session.host.setpoint[2] - (z0 + 6)) < 0.05 and not live.fatal
            assert live.session.status().state == "on"  # no Stop: the guard saw nothing

    run(go(), 300)


async def _planned_or_refused(ws, timeout: float = 90.0) -> dict:
    """The next `planned`, or the next refusal of a `move`, on the socket (a refused Go answers with nothing else)."""

    async def read() -> dict:
        while True:
            f = await ws.receive()
            assert f.type == aiohttp.WSMsgType.TEXT, f"the socket closed (code {f.data}) before the Go was answered"
            m = json.loads(f.data)
            if m.get("type") == "planned" or (m.get("type") == "refused" and m.get("re") == "move"):
                return m

    return await asyncio.wait_for(read(), loaded(timeout))


def test_a_go_pressed_at_once_after_a_stop_script_is_planned_from_where_the_hold_comes_to_rest():
    """#1833: the hold a stop-script leaves goes on moving the setpoint for a while (the daemon's brake; 3.3-3.6 mm before #1873), and a Go pressed at
    once took its start from it: its install refused it as `the machine moved while it was certified` (3 of 3). The start waits for the
    hold's setpoint to stand (Session.wait_still) and runs from there."""

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            a, me = await claimed_ws(c, hub)
            z0 = float(HOME[2])
            await enable_on(a, live, 30)
            await a.send_str(json.dumps(_move(z0 + 6, speed=0.3)))
            await next_msg(a, "planned", timeout=90)
            await until(lambda: live.session.host.setpoint[2] > z0 + 2, 60)
            await a.send_str(json.dumps({"type": "stopScript"}))
            await until(lambda: isinstance(live.session.host.mode, Hold) and not live.stops.pending(), 10)
            await a.send_str(json.dumps(_move(z0)))
            got = await _planned_or_refused(a)
            assert got["type"] == "planned", got
            await until(lambda: isinstance(live.session.host.mode, Hold) and live.started_by is None, 120)
            assert abs(live.session.host.setpoint[2] - z0) < 0.05 and not live.fatal
            await a.close()

    run(go(), 300)


def test_a_go_pressed_at_once_after_mode_move_on_a_fresh_enable_is_planned():
    """`mode move` installs a hold of its own. The frames of the rest before it were the same, so a Go pressed at once took its start from them, and
    the setpoint the hold then moved had its install refused (5 of 5)."""

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            a, me = await claimed_ws(c, hub)
            await enable_on(a, live, 30)
            await a.send_str(json.dumps({"type": "mode", "mode": "move"}))
            await a.send_str(json.dumps(_move(float(HOME[2]) + 6, speed=0.3)))
            got = await _planned_or_refused(a)
            assert got["type"] == "planned", got
            await a.close()

    run(go(), 300)


async def _rested(live) -> np.ndarray:
    """The setpoint once it is the same over half a second."""
    seen: list[np.ndarray] = []

    def stands() -> bool:
        seen.append(live.session.host.setpoint.copy())
        return len(seen) > 25 and all(np.array_equal(p, seen[-1]) for p in seen[-25:])

    await until(stands, 20)
    return seen[-1]


def _hold_that_does_not_stand(monkeypatch) -> tuple[threading.Event, threading.Event]:
    """(a start waits for the hold to stand; the hold may stand from now on)."""
    waits, stands, real = threading.Event(), threading.Event(), realsession.stood

    def stood(*judged) -> bool:
        waits.set()
        return stands.is_set() and real(*judged)

    monkeypatch.setattr(realsession, "stood", stood)
    return waits, stands


@pytest.mark.parametrize(
    "ending, why",
    [
        ({"type": "stopScript"}, "a Stop came after it was asked for"),
        ({"type": "mode", "mode": "idle"}, "superseded by mode idle"),
        ({"type": "power", "action": "release"}, "superseded by release"),
    ],
    ids=["stop-script", "mode-idle", "release"],
)
def test_a_go_that_waits_for_the_setpoint_never_starts_once_it_is_ended(monkeypatch, ending, why):
    """The Hold and the Release waited behind that start, which was certified and began to move before their turn came; the stop-script, which had
    ended it, was refused with `no script is running`."""

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            a, me = await claimed_ws(c, hub)
            await enable_on(a, live, 30)
            at = await _rested(live)
            waits, stands = _hold_that_does_not_stand(monkeypatch)
            await a.send_str(json.dumps(_move(float(HOME[2]) + 6, speed=0.3)))
            await until(waits.is_set, 10)
            await a.send_str(json.dumps(ending))
            answer = await _planned_or_refused(a, timeout=5.0)  # (before the wait's own end: 2 link s, 8 wall s)
            stands.set()
            assert answer.get("message") == f"not run: {why}", answer
            if ending["type"] == "power":
                await until(lambda: live.session.status().state == "off", 20)
            await asyncio.sleep(1.0)
            off = np.abs(live.session.host.setpoint - at).max()  # (released, the setpoint is the measured pose)
            assert isinstance(live.session.host.mode, Hold) and off < (0.1 if ending["type"] == "power" else 1e-6), off
            assert live.session.log.events("move") == [] and not live.fatal
            await a.close()

    run(go(), 300)


def test_a_stop_from_another_page_while_the_idle_park_waits_for_the_setpoint_ends_that_park(monkeypatch):
    """The idle park's thread runs no command, and it read the Stop count after its wait: the Stop was counted as one before it, and the plate drove
    108 mm by itself and was released (3 of 3)."""

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            a, me = await claimed_ws(c, hub)
            await enable_on(a, live, 30)
            at = await _rested(live)
            waits, stands = _hold_that_does_not_stand(monkeypatch)
            await a.send_str(json.dumps({"type": "park", "after": 0}))
            await a.close()  # (nobody has the machine: the idle park starts)
            await until(waits.is_set, 60)
            b = await c.ws_connect("/ws")
            await b.send_str(json.dumps({"type": "stopScript"}))
            await until(lambda: live.stops.epoch > 0 and not live.stops.pending(), 10)
            stands.set()
            await until(lambda: live.idle.pinned is not None or not isinstance(live.session.host.mode, Hold), 60)
            await asyncio.sleep(1.0)
            assert isinstance(live.session.host.mode, Hold) and np.allclose(live.session.host.setpoint, at, atol=1e-6)
            assert live.session.status().state == "on" and live.session.log.events("move") == [] and not live.fatal
            assert "a Stop" in (live.idle.pinned or ""), live.idle.pinned
            await b.close()

    run(go(), 300)


def test_park_moves_to_the_park_pose_then_releases_also_when_its_page_has_left():
    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            a, me = await claimed_ws(c, hub)
            await enable_on(a, live, 30)
            await a.send_str(json.dumps({"type": "park", "speed": 1.0}))
            assert (await next_msg(a, "planned", timeout=90))["T"] > 0
            await a.close()  # the CLI's way: it asked to park, and left
            await until(lambda: live.session.status().state == "off", 60)
            assert np.allclose(live.session.host.measured(), PARK_POSE, atol=1.0) and not live.fatal

    run(go(), 300)


def test_a_stop_during_park_does_not_release():
    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            a, me = await claimed_ws(c, hub)
            await enable_on(a, live, 30)
            await a.send_str(json.dumps({"type": "park", "speed": 0.3}))
            p = await next_msg(a, "planned", timeout=90)
            await a.send_str(json.dumps({"type": "power", "action": "stop"}))
            await until(lambda: live.session.status().state == "stopped", 10)
            await asyncio.sleep(p["T"] + realpark.SETTLE + 1)  # past where the park would have released
            z = live.session.host.measured()[2]
            assert live.session.status().state == "stopped" and z < PARK_POSE[2] - 5  # braked and holding where it was
            await a.close()

    run(go(), 300)


SHORT = PARK_POSE - np.array([0.0, 0.0, 5.0, 0.0, 0.0, 0.0])


@pytest.mark.parametrize(
    "comes, pose",
    [
        ("a Stop", PARK_POSE),
        ("a Stop just before", PARK_POSE),
        ("a Stop over the release", PARK_POSE),
        ("a move", PARK_POSE),
        ("nothing", PARK_POSE),
        ("a move", SHORT),
        ("nothing", SHORT),
    ],
    ids=[
        "a Stop",
        "a Stop just before",
        "a Stop over the release",
        "a move",
        "nothing",
        "a move, short of the pose",
        "nothing, short of the pose",
    ],
)
def test_a_stop_or_a_move_that_comes_while_a_park_judges_its_end_is_not_ended_by_it(comes, pose):
    """#593: a Stop admitted during the release's reads (power_rules), or just before with its hold not in yet, must stop it before its write; one that comes over the
    written release makes the daemon drop it, which is no fault of the link; so must a move that took the machine once the pose was read, or its drives go off under it, or it is held where it stands for a park that is no more."""
    wrote: list = []
    go = Go(SimpleNamespace(T=1.0), t0=0.0, park=True)
    move = Go(SimpleNamespace(T=1.0), t0=2.0)

    def measured():
        if comes == "a move":  # (as the pose is read)
            host.mode = move
        return pose

    def power_rules(action):
        if comes == "a Stop":
            live.stops.epoch += 1

    def send_power(action, by):
        if comes == "a Stop over the release":
            live.stops.epoch += 1
            raise LinkError("refused: superseded by emergency stop")
        wrote.append(action)

    host = host_stub(mode=go, t=1.0 + realpark.SETTLE + 0.1, power="on", setpoint=pose, measured=measured)
    session = session_stub(host=host, power_rules=power_rules, send_power=send_power)
    live = real_live(session, lambda m: None)
    if comes == "a Stop just before":
        live.stops.epoch += 1
        live.stops.take_token()
    realpark.settle(live, session, go)
    if comes != "nothing":
        assert wrote == [] and host.mode is (move if comes == "a move" else go), "it ended what came"
        assert go.parked is None and live.idle.pinned is None  # (its record does not say parked)
    else:
        parked = pose is PARK_POSE
        assert wrote == (["release"] if parked else []) and isinstance(host.mode, Hold)
        assert (go.parked is not None) == parked and ("not at the park pose" in (live.idle.pinned or "")) != parked
