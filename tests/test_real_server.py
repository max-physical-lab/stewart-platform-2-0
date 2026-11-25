"""`--machine emu` through the server (host/server.py make_app(machine=…)): the pages' /ws sees the real machine, one page leads
(the lease), and the host is never left driving for a page that is gone: its mode becomes Hold at the setpoint, the drives are not
released. Two ws clients on the emulated G474 (no serial device is opened); in the lane with n = 2."""

import asyncio
import json
import os

import numpy as np
from aiohttp.test_utils import TestClient, TestServer

from host import machsel, reallive
from host.host import Follow, Hold
from host.server import make_app
from hwc.serve.app import HUB

SCALE = float(os.environ.get("SP2_EMU_SCALE", "0.25"))


async def _next(ws, kind, timeout=30.0, **want):
    """The next message of `kind` (with these fields) on the socket."""
    end = asyncio.get_running_loop().time() + timeout
    while True:
        m = json.loads((await ws.receive(timeout=max(0.1, end - asyncio.get_running_loop().time()))).data)
        if m.get("type") == kind and all(m.get(k) == v for k, v in want.items()):
            return m


async def _until(pred, timeout=10.0):
    end = asyncio.get_running_loop().time() + timeout
    while not pred():
        assert asyncio.get_running_loop().time() < end, "timed out"
        await asyncio.sleep(0.05)


def test_the_page_sees_the_machine_one_page_claims_and_a_gone_leader_leaves_a_hold():
    async def go():
        app = make_app(prewarm=True, machine=machsel.parse("emu"), scale=SCALE)
        async with TestClient(TestServer(app)) as c:
            hub = app[HUB]
            a, b = await c.ws_connect("/ws"), await c.ws_connect("/ws")
            ha, hb = await _next(a, "hello", 120), await _next(b, "hello", 120)
            live = hub.live
            assert isinstance(live, reallive.RealLive) and "sim" not in ha and ha["you"] != hb["you"]
            fa = await _next(a, "frame")
            assert fa["driver"] is None and np.isfinite(fa["host"]["joints"]).all()
            calls = []
            run = live.session.machine
            power = run.power
            run.power = lambda action, *args: (calls.append(action), power(action, *args))[1]  # what reaches the G474

            await a.send_str(json.dumps({"type": "claim"}))  # A leads
            await _until(lambda: hub.lease.holder == ha["you"])
            await b.send_str(json.dumps({"type": "claim"}))  # B is refused: a page leads
            r = await _next(b, "refused")
            assert r["re"] == "claim" and f"#{ha['you']}" in r["message"]
            await b.send_str(json.dumps({"type": "power", "action": "enable"}))
            assert "another page" in (await _next(b, "refused"))["message"]
            assert hub.lease.holder == ha["you"] and (await _next(a, "frame"))["driver"] == ha["you"]

            live.drive(ha["you"], Follow(lambda t: live.session.host.setpoint))  # A's mode is running
            assert not isinstance(live.session.host.mode, Hold)
            await a.close()  # A leaves: its mode ends in a Hold, nobody released anything
            await _until(lambda: isinstance(live.session.host.mode, Hold) and hub.lease.holder is None)
            assert live.started_by is None and "release" not in calls
            assert (await _next(b, "error"))["message"].startswith("holding:")

            await b.send_str(json.dumps({"type": "claim"}))  # B takes over, starts a mode, and is itself taken over
            await _until(lambda: hub.lease.holder == hb["you"])
            live.drive(hb["you"], Follow(lambda t: live.session.host.setpoint))
            hub.lease.last -= 6.0  # B has been silent past the lease
            c2 = await c.ws_connect("/ws")
            h2 = await _next(c2, "hello")
            await c2.send_str(json.dumps({"type": "claim"}))
            await _until(lambda: hub.lease.holder == h2["you"])
            await _until(lambda: isinstance(live.session.host.mode, Hold))
            assert "release" not in calls
            await b.close()
            await c2.close()
            await asyncio.sleep(0.2)
            assert live.thread.is_alive() and live.gate.open  # nobody watches: the host goes on
    asyncio.run(go())


def test_a_host_that_died_is_not_rebuilt_by_the_next_page():
    async def go():
        app = make_app(prewarm=True, machine=machsel.parse("emu"), scale=SCALE)
        async with TestClient(TestServer(app)) as c:
            hub = app[HUB]
            ws = await c.ws_connect("/ws")
            await _next(ws, "hello", 120)
            first = hub.live
            assert isinstance(first, reallive.RealLive)
            first.session.runner.failed = "RuntimeError: a mode's bug"  # what host/realrun.py says when the tick dies
            e = await _next(ws, "error")
            assert e["fatal"] and "Restart the server" in e["message"]
            await ws.close()
            ws = await c.ws_connect("/ws")
            e = await _next(ws, "error")
            assert e["fatal"] and "the host died" in e["message"] and hub.live is None
            await ws.close()
    asyncio.run(go())
