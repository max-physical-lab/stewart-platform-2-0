"""The server's live session lifecycle (host/server.py): built at startup, paused while no page
watches, the same session for the next page (a reload does not rebuild the machine)."""

import asyncio
import json

from aiohttp.test_utils import TestClient, TestServer

from host.live import Live
from host.server import make_app
from hwc.serve.app import HUB


def test_the_session_is_prebuilt_paused_and_kept_across_pages():
    async def go():
        app = make_app(prewarm=True)
        async with TestClient(TestServer(app)) as c:
            session = app[HUB]
            for _ in range(600):  # the cold build: seconds
                if session.live is not None:
                    break
                await asyncio.sleep(0.1)
            live = session.live
            assert isinstance(live, Live) and not live.gate.watched and not live.gate.open  # built before any page, nobody watching
            t0 = live.plant.t
            await asyncio.sleep(0.3)
            assert live.plant.t == t0  # paused: no simulated time
            ws = await c.ws_connect("/ws")
            assert json.loads((await ws.receive(timeout=30)).data)["type"] == "hello"
            assert live.gate.open
            while json.loads((await ws.receive(timeout=10)).data)["type"] != "frame":
                pass
            await ws.close()
            for _ in range(50):
                if not live.gate.open:
                    break
                await asyncio.sleep(0.05)
            assert not live.gate.watched and session.live is live  # kept for the next page
            ws = await c.ws_connect("/ws")  # a reload: the same machine
            assert json.loads((await ws.receive(timeout=5)).data)["type"] == "hello"
            assert session.live is live and live.gate.open
            await ws.close()
    asyncio.run(go())


def test_a_page_joining_while_the_session_builds_gets_it_and_a_dead_one_is_replaced():
    async def go():
        app = make_app(prewarm=True)
        async with TestClient(TestServer(app)) as c:
            session = app[HUB]
            ws = await c.ws_connect("/ws")  # at once: the prewarm still building holds the lock
            assert json.loads((await ws.receive(timeout=60)).data)["type"] == "hello"
            first = session.live
            assert first is not None and first.gate.open
            await ws.close()
            first.stop()  # a session whose thread died (a fatal error)
            ws = await c.ws_connect("/ws")
            assert json.loads((await ws.receive(timeout=60)).data)["type"] == "hello"
            assert session.live is not first and session.live is not None and session.live.thread.is_alive()
            await ws.close()
    asyncio.run(go())


def test_every_request_is_guarded_the_pages_files_and_runs_too():
    """hwc.serve.access guards the whole app (the static files and /runs/ skipped the check once):
    no session is built for it."""
    async def go():
        async with TestClient(TestServer(make_app())) as c:
            for path in ("/control.html", "/runs/index.json", "/api/inspect", "/ws"):
                r = await c.get(path, headers={"Host": f"rebound.example:{c.port}"})
                assert r.status == 403 and "not this computer" in await r.text()
                r = await c.get(path, headers={"Origin": "http://evil.example"})
                assert r.status == 403 and "origin" in await r.text()
            assert (await c.get("/control.html")).status == 200
    asyncio.run(go())
