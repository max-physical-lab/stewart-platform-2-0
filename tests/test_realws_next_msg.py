"""The test harness's next_msg when the hub stops before the message comes: a fatal error (no live session: its build failed) or a closed
socket. Both name the server's reason; neither is a TypeError from parsing a close frame's code as JSON."""

import json

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from tests.realws import next_msg, run


def _hub_that_stops(reason: str | None):
    async def ws_route(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        if reason is not None:
            await ws.send_str(json.dumps({"type": "error", "message": reason, "fatal": True}))
        await ws.close()
        return ws

    app = web.Application()
    app.router.add_get("/ws", ws_route)
    return app


def _hello_after(app_reason):
    async def body():
        async with TestClient(TestServer(_hub_that_stops(app_reason))) as c:
            ws = await c.ws_connect("/ws")
            await next_msg(ws, "hello", 5)

    return body


def test_a_hub_that_stops_on_a_fatal_error_names_its_reason():
    with pytest.raises(AssertionError, match="the server stopped before hello: no live session: collision.npz is stale"):
        run(_hello_after("no live session: collision.npz is stale")(), timeout=30)


def test_a_socket_closed_with_no_message_is_a_named_failure_not_a_type_error():
    with pytest.raises(AssertionError, match=r"the socket closed \(code 1000\) before hello .*no message yet"):
        run(_hello_after(None)(), timeout=30)
