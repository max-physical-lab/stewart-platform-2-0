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
            assert live is not None and not live.gate.watched and not live.gate.open  # built before any page, nobody watching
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
            session = app[SESSION]
            ws = await c.ws_connect("/ws")  # at once: the prewarm still building holds the lock
            assert json.loads((await ws.receive(timeout=60)).data)["type"] == "hello"
            first = session.live
            assert first is not None and first.gate.open
            await ws.close()
            first.stop()  # a session whose thread died (a fatal error)
            ws = await c.ws_connect("/ws")
            assert json.loads((await ws.receive(timeout=60)).data)["type"] == "hello"
            assert session.live is not first and session.live.thread.is_alive()
            await ws.close()
    asyncio.run(go())


def test_pages_by_the_bound_address_drive_it_other_names_do_not():
    from aiohttp.test_utils import make_mocked_request

    from host.server import _local

    def why(app, host, origin=None):
        headers = {"Host": host} | ({"Origin": origin} if origin else {})
        return _local(make_mocked_request("GET", "/ws", headers=headers, app=app))
    ip = "100.118.39.104"
    own, bound = make_app(), make_app(bind=ip)
    assert why(own, "127.0.0.1:8710") is None and why(bound, "localhost:8730") is None
    assert why(own, f"{ip}:8730") is not None  # not bound there: not this computer's page
    assert why(bound, f"{ip}:8730", f"http://{ip}:8730") is None
    assert why(bound, f"{ip}:8730", "http://evil.example") is not None  # another site's page
    assert why(bound, "rebound.example:8730") is not None  # a DNS-rebound name
