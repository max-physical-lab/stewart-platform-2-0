"""The simulated hub's lease (host/leasing.py through host/policy.py admit): its frames say who drives, a lapsed lease is taken by a
claim (strict, P1.6), a restored session reads the hub's lease, and a claim is taken while paused (D18). The sim server, no device."""

import json
from types import SimpleNamespace

from aiohttp.test_utils import TestClient, TestServer
from hwc.serve.app import HUB

from host import leasing, server, warming
from host.server import make_app
from tests.realws import next_msg, run, until


async def _page(c):
    ws = await c.ws_connect("/ws")
    return ws, (await next_msg(ws, "hello", 120))["you"]


def test_sim_frame_carries_driver_and_lease():
    async def go():
        app = make_app(prewarm=True)
        async with TestClient(TestServer(app)) as c:
            a, me = await _page(c)
            f = await next_msg(a, "frame")
            assert f["driver"] is None and f["lease"] == {"holder": None, "who": None, "ttl": None}
            await a.send_str(json.dumps({"type": "claim", "who": "test"}))
            await until(lambda: app[HUB].lease.holder == me)
            f = await next_msg(a, "frame")
            assert f["driver"] == me and f["lease"]["holder"] == me and f["lease"]["who"] == "test" and 0 < f["lease"]["ttl"] <= 5
            await a.close()
    run(go())


def test_sim_takeover_needs_claim_after_lapse(monkeypatch):
    monkeypatch.setattr(leasing, "STRICT_TAKEOVER", True)

    async def go():
        app = make_app(prewarm=True)
        async with TestClient(TestServer(app)) as c:
            hub = app[HUB]
            (a, ya), (b, yb) = await _page(c), await _page(c)
            await a.send_str(json.dumps({"type": "claim"}))
            await until(lambda: hub.lease.holder == ya)
            hub.lease.last -= 6.0  # a silent past the lease
            await b.send_str(json.dumps({"type": "mode", "mode": "idle"}))
            assert f"page #{ya}" in (await next_msg(b, "refused", re="mode"))["message"]  # not a plain command: a claim
            await b.send_str(json.dumps({"type": "claim"}))
            await until(lambda: hub.lease.holder == yb)
            await a.close()
            await b.close()
    run(go())


def test_restored_session_takes_the_hubs_lease(monkeypatch):
    """Built or restored (host/warming.py), the session reads the hub's lease (host/server.py _with_lease): never one of its own."""
    monkeypatch.setattr(warming, "build", lambda keep, emit: SimpleNamespace())
    cfg = server.config()
    live = cfg.build(lambda m: None)
    assert live.lease is cfg.lease and cfg.on_page is not None  # pyright: ignore[reportAttributeAccessIssue]


def test_sim_claim_while_paused_is_taken():
    async def go():
        app = make_app(prewarm=True)
        async with TestClient(TestServer(app)) as c:
            hub = app[HUB]
            a, me = await _page(c)
            await a.send_str(json.dumps({"type": "sim", "action": "pause", "on": True}))
            await until(lambda: hub.live is not None and hub.live.gate.paused)  # pyright: ignore[reportAttributeAccessIssue] -- the sim's Live
            await a.send_str(json.dumps({"type": "claim"}))  # D18: a claim moves nothing; a paused sim takes it
            await until(lambda: hub.lease.holder == me)
            await a.send_str(json.dumps({"type": "sim", "action": "pause", "on": False}))
            await a.close()
    run(go())
