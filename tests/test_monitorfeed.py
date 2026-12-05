"""host/tools/monitorfeed.py: the real hub's frames reach every monitor page one way; nothing a page sends goes upstream; the upstream is
open only while a page watches; a hub that goes away is said, and its return resumes the feed."""

import asyncio
import json

from aiohttp import WSMsgType, web
from aiohttp.test_utils import TestClient, TestServer

from host.tools import monitorfeed

HELLO = {"type": "hello", "kind": "real", "boardStates": {}}


def _upstream(got: list, conns: list):
    """A fake real hub: hello, a refusal addressed to its page, then frames until closed; records what it is sent."""

    async def ws(request):
        sock = web.WebSocketResponse()
        await sock.prepare(request)
        conns.append(sock)
        await sock.send_str(json.dumps(HELLO))
        await sock.send_str(json.dumps({"type": "refused", "to": 3, "message": "not yours"}))

        async def frames():
            n = 0
            while not sock.closed:
                n += 1
                await sock.send_str(json.dumps({"type": "frame", "t": n, "board": {"state": "off"}}))
                await asyncio.sleep(0.01)

        task = asyncio.create_task(frames())
        async for m in sock:
            got.append(m.data)
        task.cancel()
        return sock

    app = web.Application()
    app.router.add_get("/ws", ws)
    return app


async def _until(ws, pred, n=200):
    for _ in range(n):
        m = await asyncio.wait_for(ws.receive(), 2.0)
        if m.type == WSMsgType.TEXT and pred(json.loads(m.data)):
            return json.loads(m.data)
    raise AssertionError("not seen")


def test_relayed_one_way_open_only_while_watched_and_a_lost_hub_said():
    async def go():
        got, conns = [], []
        up = TestServer(_upstream(got, conns))
        await up.start_server()
        url = f"ws://{up.host}:{up.port}/ws"
        app = web.Application()
        app.router.add_get("/ws/monitor", monitorfeed.handler(url, backoff=(0.05, 0.1)))
        async with TestClient(TestServer(app)) as c:
            assert conns == []  # no page: no upstream
            a = await c.ws_connect("/ws/monitor")
            b = await c.ws_connect("/ws/monitor")
            for page in (a, b):
                assert (await _until(page, lambda m: m["type"] == "monitor" and m["up"]))["source"] == url
                assert (await _until(page, lambda m: m["type"] == "hello")) == HELLO
                assert (await _until(page, lambda m: m["type"] == "frame"))["board"] == {"state": "off"}
            await a.send_str(json.dumps({"type": "power", "action": "enable"}))  # a command: dropped here
            await _until(b, lambda m: m["type"] == "frame")
            assert got == [] and len(conns) == 1  # nothing upstream; one connection for both pages
            await conns[0].close()  # the real hub drops the connection
            assert not (await _until(b, lambda m: m["type"] == "monitor"))["up"]
            assert (await _until(b, lambda m: m["type"] == "monitor"))["up"]  # retried after the backoff: back
            await _until(b, lambda m: m["type"] == "frame")
            assert len(conns) == 2
            await a.close()
            await b.close()
            await asyncio.sleep(0.05)
            assert conns[1].closed  # the last page gone: the upstream closed
        await up.close()

    asyncio.run(go())


def test_the_source_is_the_real_hubs_ws():
    assert monitorfeed.source().endswith(":8731/ws") and monitorfeed.source().startswith("ws://")
