"""The server's live session lifecycle (host/server.py): built at startup, paused while no page
watches, the same session for the next page (a reload does not rebuild the machine)."""

import asyncio
import json

from aiohttp.test_utils import TestClient, TestServer

from host.server import SESSION, make_app


def test_the_session_is_prebuilt_paused_and_kept_across_pages():
    async def go():
        app = make_app(prewarm=True)
        async with TestClient(TestServer(app)) as c:
            session = app[SESSION]
            for _ in range(600):  # the cold build: seconds
                if session.live is not None:
                    break
                await asyncio.sleep(0.1)
            live = session.live
            assert live is not None and live.paused  # built before any page, nobody watching
            t0 = live.plant.t
            await asyncio.sleep(0.3)
            assert live.plant.t == t0  # paused: no simulated time
            ws = await c.ws_connect("/ws")
            assert json.loads((await ws.receive(timeout=30)).data)["type"] == "hello"
            assert not live.paused
            while json.loads((await ws.receive(timeout=10)).data)["type"] != "frame":
                pass
            await ws.close()
            for _ in range(50):
                if live.paused:
                    break
                await asyncio.sleep(0.05)
            assert live.paused and session.live is live  # kept for the next page
            ws = await c.ws_connect("/ws")  # a reload: the same machine
            assert json.loads((await ws.receive(timeout=5)).data)["type"] == "hello"
            assert session.live is live and not live.paused
            await ws.close()
    asyncio.run(go())
