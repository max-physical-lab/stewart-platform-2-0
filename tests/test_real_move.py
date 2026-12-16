"""host/served/realmove.py: Go on the served (emulated) machine through the ws and the lease: refused cold and out of range, a dry plan that
drives nothing, then a move that runs to a Hold at its target, also when its page leaves mid-way (the Z-move page is retired with the
legs daemon), and park (host/served/realpark.py)."""

import asyncio
import json
from typing import Any

import numpy as np

from host.base.rigdata import PARK_POSE
from host.served import realpark
from host.session.host import Hold
from host.cal.calibrate import HOME

from tests.realws import claimed_ws, emu_server, enable_on, frame_where, next_msg, run, until
from tests.livestub import live_stub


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


def test_a_stop_admitted_while_the_parks_release_reads_voids_the_release():
    """#593: the release's reads (power_rules) come after the mode check; a Stop admitted in that window must stop the release before its write."""
    from types import SimpleNamespace

    from host.base.rigdata import PARK_POSE
    from tests.livestub import session_stub

    class Stops:
        epoch = 0

        def admitted_epoch(self, command_epoch):
            return self.epoch

        def came_since(self, epoch):
            return epoch != self.epoch

        def check(self, epoch):
            if epoch != self.epoch:
                raise ValueError("not run: a Stop came while it was certified")

    stops, wrote, held = Stops(), [], []
    go: Any = SimpleNamespace(t0=0.0, plan=SimpleNamespace(T=1.0))
    host = SimpleNamespace(mode=go, measured=lambda: PARK_POSE, t=1.5)
    session = session_stub(
        host=host,
        power_rules=lambda action: setattr(stops, "epoch", stops.epoch + 1),  # the Stop is admitted during the reads
        send_power=lambda action: wrote.append(action),
    )
    live = live_stub(stops=stops, hold=lambda *a: held.append(a))
    realpark.settle(live, session, go)
    assert wrote == [] and held == [], "a Stop admitted during the reads did not void the release"
    session.power_rules = lambda action: None  # the control: no Stop, the release goes and the park is held as parked
    realpark.settle(live, session, go)
    assert wrote == ["release"] and held == [()]
