"""host/tools/monitorfeed.py: the real hub's frames reach every monitor page one way; nothing a page sends goes upstream; the upstream is
open only while a page watches; a hub that goes away is said (and its stale hello dropped), and its return resumes the feed; a message
it addressed to one page, or one that is not JSON, is not relayed and does not end the feed."""

import asyncio
import json

from aiohttp import WSMsgType, web
from aiohttp.test_utils import TestClient, TestServer

from host.tools import monitorfeed

HELLO = {"type": "hello", "kind": "real", "boardStates": {}}


class Hub:
    """A fake real hub: hello, a refusal addressed to its page, a line that is not JSON, then frames until closed. Records what it is
    sent (of any type) and every connection; `accept` cleared: it refuses new connections (503)."""

    def __init__(self):
        self.got, self.conns, self.ended = [], [], asyncio.Event()
        self.accept = asyncio.Event()
        self.accept.set()
        self.app = web.Application()
        self.app.router.add_get("/ws", self.ws)

    async def ws(self, request):
        if not self.accept.is_set():
            raise web.HTTPServiceUnavailable()
        sock = web.WebSocketResponse()
        await sock.prepare(request)
        self.conns.append(sock)
        await sock.send_str(json.dumps(HELLO))
        await sock.send_str(json.dumps({"type": "refused", "to": 3, "message": "not yours"}))
        await sock.send_str("not json {")

        async def frames():
            n = 0
            while not sock.closed:
                n += 1
                await sock.send_str(json.dumps({"type": "frame", "t": n, "board": {"state": "off"}}))
                await asyncio.sleep(0.01)

        task = asyncio.create_task(frames())
        async for m in sock:
            self.got.append((m.type, m.data))
        task.cancel()
        self.ended.set()
        return sock


async def _until(ws, pred, n=400):
    for _ in range(n):
        m = await asyncio.wait_for(ws.receive(), 3.0)
        if m.type == WSMsgType.TEXT and pred(json.loads(m.data)):
            return json.loads(m.data)
    raise AssertionError("not seen")


def test_relayed_one_way_open_only_while_watched_and_a_lost_hub_said():
    async def go():
        hub = Hub()
        up = TestServer(hub.app)
        await up.start_server()
        url = f"ws://{up.host}:{up.port}/ws"
        app = web.Application()
        app.router.add_get("/ws/monitor", monitorfeed.handler(url, backoff=(0.05, 0.05)))
        async with TestClient(TestServer(app)) as c:
            assert hub.conns == []  # no page: no upstream
            a = await c.ws_connect("/ws/monitor")
            b = await c.ws_connect("/ws/monitor")
            for page in (a, b):
                assert (await _until(page, lambda m: m["type"] == "hello")) == HELLO
                assert (await _until(page, lambda m: m["type"] == "frame"))["board"] == {"state": "off"}
            for msg in ({"type": "power", "action": "enable"}, {"type": "claim"}):  # commands: dropped here
                await a.send_str(json.dumps(msg))
            await a.send_bytes(b"\x00\x01")
            await _until(b, lambda m: m["type"] == "frame")
            assert hub.got == [] and len(hub.conns) == 1  # nothing upstream, of any kind; one connection for both pages
            hub.accept.clear()  # the real hub goes and stays away
            await hub.conns[0].close()
            down = await _until(
                b, lambda m: m["type"] == "monitor" and m["state"] == "down" and "does not answer" in (m["why"] or "")
            )
            assert down["source"] == url
            hub.accept.set()  # back: the feed resumes by itself
            await _until(b, lambda m: m["type"] == "monitor" and m["state"] == "up")
            assert (
                await _until(b, lambda m: m["type"] == "hello")
            ) == HELLO  # the same hello again: the page dropped it when told down
            await _until(b, lambda m: m["type"] == "frame")
            hub.ended.clear()
            await a.close()
            await b.close()
            await asyncio.wait_for(hub.ended.wait(), 3.0)  # the last page gone: the upstream closed
            assert hub.got == []
        await up.close()

    asyncio.run(go())


def test_the_source_is_the_real_hubs_ws():
    assert monitorfeed.source().endswith(":8731/ws") and monitorfeed.source().startswith("ws://")
