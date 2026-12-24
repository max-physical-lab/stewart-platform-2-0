"""`--machine emu` through the server (host/server.py make_app(machine=…)): the pages' /ws sees the real machine, one page leads
(the lease), and the host is never left driving for a page that is gone: its mode becomes Hold at the setpoint, the drives are not
released. Two ws clients on the emulated G474 (no serial device is opened); in the lane with n = 2."""

import asyncio
import json

import numpy as np
import pytest
from aiohttp.test_utils import TestClient, TestServer

from host.calrun.consistency import CAMERA
from host.session import machsel
from host.served import reallive
from host.session.host import Follow, Hold
from host.rules.opening import Opening
from host.server import make_app
from hwc.serve.app import HUB

from tests.emufix import dark_start
from tests.realws import SCALE, frame_where, next_msg, pumping, run, until


@pytest.mark.usefixtures("patient_emulator")
def test_the_page_sees_the_machine_one_page_claims_and_a_gone_leader_leaves_a_hold():
    async def go():
        app = make_app(prewarm=True, machine=machsel.parse("emu"), opening=Opening(SCALE))
        async with TestClient(TestServer(app)) as c:
            pumping(c)  # (the pages below are read all the time: a paused computer does not close the leader's socket)
            hub = app[HUB]
            a, b = await c.ws_connect("/ws"), await c.ws_connect("/ws")
            # both read at once: a page not reading for the build's length misses the server's heartbeat and is closed (a real page always reads)
            with dark_start():
                ha, hb = await asyncio.gather(next_msg(a, "hello", 120), next_msg(b, "hello", 120))
            live = hub.live
            assert isinstance(live, reallive.RealLive) and "kMax" in ha["sim"] and ha["you"] != hb["you"]
            fa = await next_msg(a, "frame")
            assert fa["driver"] is None and np.isfinite(fa["q"]).all()
            calls = []
            run = live.session.machine
            power = run.power
            run.power = lambda action, *args: (calls.append(action), power(action, *args))[1]  # what reaches the G474

            await a.send_str(json.dumps({"type": "claim"}))  # A leads
            await until(lambda: hub.lease.holder == ha["you"])
            await b.send_str(json.dumps({"type": "claim"}))  # B is refused: a page leads
            r = await next_msg(b, "refused")
            assert r["re"] == "claim" and f"#{ha['you']}" in r["message"]
            await b.send_str(json.dumps({"type": "power", "action": "enable"}))
            assert "another page" in (await next_msg(b, "refused"))["message"]
            assert hub.lease.holder == ha["you"]
            await frame_where(
                a, lambda m: m["driver"] == ha["you"]
            )  # (the pumped page has older frames queued: the first from the claim on says who leads)

            live.consistency.look(CAMERA, True)
            live.drive(ha["you"], Follow(lambda t: live.session.host.setpoint))  # A's mode is running
            assert not isinstance(live.session.host.mode, Hold)
            await a.close()  # A leaves: its mode ends in a Hold, nobody released anything
            await until(lambda: isinstance(live.session.host.mode, Hold) and hub.lease.holder is None)
            assert live.started_by is None and "release" not in calls
            assert (await next_msg(b, "error"))["message"].startswith("holding:")

            await b.send_str(json.dumps({"type": "claim"}))  # B takes over, starts a mode, and is itself taken over
            await until(lambda: hub.lease.holder == hb["you"])
            live.consistency.look(CAMERA, True)
            live.drive(hb["you"], Follow(lambda t: live.session.host.setpoint))
            hub.lease.last -= 6.0  # B has been silent past the lease
            c2 = await c.ws_connect("/ws")
            h2 = await next_msg(c2, "hello")
            await c2.send_str(json.dumps({"type": "claim"}))
            await until(lambda: hub.lease.holder == h2["you"])
            await until(lambda: isinstance(live.session.host.mode, Hold))
            assert "release" not in calls
            await b.close()
            await c2.close()
            await asyncio.sleep(0.2)
            assert live.thread.is_alive() and live.gate.open  # nobody watches: the host goes on

    run(go())


def test_a_host_that_died_is_not_rebuilt_by_the_next_page(monkeypatch):
    """Recovery from a dead host is the process's restart (exit 75, launchd: tests/test_real_fatal_exit.py), which builds a new machine
    and a new keeper; nothing in the process reopens the old machine (#1507: a reopened daemon would count relabels from 0)."""

    async def go():
        app = make_app(prewarm=True, machine=machsel.parse("emu"), opening=Opening(SCALE))
        async with TestClient(TestServer(app)) as c:
            hub = app[HUB]
            ws = await c.ws_connect("/ws")
            with dark_start():
                await next_msg(ws, "hello", 120)
            first = hub.live
            assert isinstance(first, reallive.RealLive)
            first.session.runner.failed = (
                "RuntimeError: a mode's bug"  # what host/served/rtrun.py says when the tick dies
            )
            e = await next_msg(ws, "error")
            assert e["fatal"] and "Restart the server" in e["message"]
            await ws.close()
            ws = await c.ws_connect("/ws")
            e = await next_msg(ws, "error")
            assert e["fatal"] and "the host died" in e["message"]
            await until(
                lambda: hub.live is None
            )  # the hub clears its session after it has answered the page, not before: wait for the clear (#1452)
            await ws.close()

    run(go())
