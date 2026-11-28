"""host/realmove.py: Go on the served (emulated) machine through the ws and the lease: refused cold and out of range, a dry plan that
drives nothing, then a move that runs to a Hold at its target; and the Z-move page (web/zmove.html) is served."""

import json

import numpy as np

from host.host import Hold
from ident.calibrate import HOME

from tests.realws import emu_server, next_msg, run, until
from tests.test_real_scripts import _enabled


def _move(z, **kw):
    return {"type": "move", "target": [0, 0, z, 0, 0, 0], "speed": 1.0, **kw}


def test_move_is_refused_cold_and_out_of_range_then_a_dry_plan_drives_nothing_and_a_go_runs_to_a_hold():
    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            a, me = await _enabled(c, hub)
            z0 = float(HOME[2])
            held = live.session.host.setpoint.copy()  # where the machine holds before any plan
            await a.send_str(json.dumps(_move(z0 + 4)))
            assert "Enable it first" in (await next_msg(a, "refused", re="move"))["message"]
            await a.send_str(json.dumps({"type": "power", "action": "enable"}))
            await until(lambda: live.session.status().state == "on", 30)
            for bad in (0, 1.5, "fast", True):
                await a.send_str(json.dumps(_move(z0 + 4, speed=bad)))
                assert "speed" in (await next_msg(a, "refused", re="move"))["message"]
            await a.send_str(json.dumps({"type": "move", "target": [0, 0, 1e6, 0, 0, 0], "speed": 1}))
            assert "motion space" in (await next_msg(a, "refused", re="move", timeout=90))["message"]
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
            assert live.session.mode == "move" and (await next_msg(a, "frame", mode="move"))["host"]["move"] is None  # D9: still Move
            assert abs(live.session.host.setpoint[2] - (z0 + 4)) < 0.05
            await a.close()
    run(go(), 300)


def test_the_z_move_page_is_served():
    async def go():
        async with emu_server() as (c, _hub, _live):
            for path in ("/zmove.html", "/zmove/main.js", "/zmove/gauge.js", "/zmove/zmove.css"):
                r = await c.get(path)
                assert r.status == 200, path
    run(go(), 120)
