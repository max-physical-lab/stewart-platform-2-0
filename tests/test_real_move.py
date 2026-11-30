"""host/realmove.py: Go on the served (emulated) machine through the ws and the lease: refused cold and out of range, a dry plan that
drives nothing, then a move that runs to a Hold at its target, also when its page leaves mid-way (X79); (the Z-move page is retired with the
legs daemon: P1.8)."""

import json

import numpy as np

from host.host import Hold
from ident.calibrate import HOME

from tests.realws import emu_server, frame_where, next_msg, run, until
from tests.test_real_scripts import _enabled


def _move(z, **kw):
    return {"type": "move", "target": [0, 0, z, 0, 0, 0], "speed": 1.0, **kw}


def test_move_is_refused_cold_and_out_of_range_then_a_dry_plan_drives_nothing_and_a_go_runs_to_a_hold():
    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            a, me = await _enabled(c, hub)
            z0 = float(HOME[2])
            await a.send_str(json.dumps(_move(z0 + 4)))
            assert "Enable it first" in (await next_msg(a, "refused", re="move"))["message"]
            await a.send_str(json.dumps({"type": "power", "action": "enable"}))
            await until(lambda: live.session.status().state == "on", 30)
            for bad in (0, 1.5, "fast", True):
                await a.send_str(json.dumps(_move(z0 + 4, speed=bad)))
                assert "speed" in (await next_msg(a, "refused", re="move"))["message"]
            await a.send_str(json.dumps({"type": "move", "target": [0, 0, 1e6, 0, 0, 0], "speed": 1}))
            assert "motion space" in (await next_msg(a, "refused", re="move", timeout=90))["message"]
            held = live.session.host.setpoint.copy()  # where the machine holds once on (Enable holds where it stands), before any plan
            await a.send_str(json.dumps(_move(z0 + 4, dry=True)))
            p = await next_msg(a, "planned", timeout=90)
            assert p["dry"] is True and p["Tmin"] > 0 and p["T"] == p["Tmin"]
            assert live.session.mode == "hold" and np.allclose(live.session.host.setpoint, held, atol=1e-6)  # nothing was driven
            await a.send_str(json.dumps(_move(z0 + 4, speed=0.5)))
            p = await next_msg(a, "planned", timeout=90)
            assert p["dry"] is False and p["T"] == np.float64(p["Tmin"] / 0.5) or abs(p["T"] - 2 * p["Tmin"]) < 1e-6
            f = await next_msg(a, "frame", timeout=60, mode="move")
            assert f["host"]["move"]["T"] == p["T"]
            await a.send_str(json.dumps(_move(z0 + 8)))
            assert "still moving" in (await next_msg(a, "refused", re="move"))["message"]
            await until(lambda: isinstance(live.session.host.mode, Hold) and live.started_by is None, 120)  # it ran its length: held, by the watchdog
            assert live.session.mode == "move"  # D9: still Move, the move over
            await frame_where(a, lambda m: m.get("mode") == "move" and m["host"]["move"] is None)
            assert abs(live.session.host.setpoint[2] - (z0 + 4)) < 0.05
            await a.close()
    run(go(), 300)




def test_a_move_whose_page_leaves_runs_to_its_end_and_holds_there():
    """X79 (11-30, the real machine): the CLI sends a move and leaves with its reply. Held mid-way, the setpoint's speed dropped to 0 in one
    tick (30,394 deg/s² commanded: the X68 guard stopped the machine and the host died). A certified move ends at rest: it runs to its end."""
    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            a, me = await _enabled(c, hub)
            z0 = float(HOME[2])
            await a.send_str(json.dumps({"type": "power", "action": "enable"}))
            await until(lambda: live.session.status().state == "on", 30)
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
