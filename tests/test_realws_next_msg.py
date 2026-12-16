"""The test harness's next_msg when the hub stops before the message comes: a fatal error (no live session: its build failed) or a closed
socket. Both name the server's reason; neither is a TypeError from parsing a close frame's code as JSON. A failure also names the errors
and refusals heard (#952) and the event loop's longest stall (#758)."""

import asyncio
import json
import re
import time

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
    with pytest.raises(
        AssertionError, match="the server stopped before hello: no live session: collision.npz is stale"
    ):
        run(_hello_after("no live session: collision.npz is stale")(), timeout=30)


def test_a_socket_closed_with_no_message_is_a_named_failure_not_a_type_error():
    with pytest.raises(AssertionError, match=r"the socket closed \(code 1000\) before hello .*no message yet"):
        run(_hello_after(None)(), timeout=30)


def _wait_for_recorded(route):
    async def body():
        app = web.Application()
        app.router.add_get("/ws", route)
        async with TestClient(TestServer(app)) as c:
            ws = await c.ws_connect("/ws")
            await next_msg(ws, "recorded", 5)

    return body


def test_an_error_that_answers_instead_is_named_in_the_failure():
    async def route(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_str(json.dumps({"type": "error", "message": "record t1: the worker is gone"}))
        await ws.send_str(json.dumps({"type": "frame"}))
        await ws.close()
        return ws

    with pytest.raises(AssertionError, match=r"last message: frame; errors heard: record t1: the worker is gone;"):
        run(_wait_for_recorded(route)(), timeout=30)


def test_a_refusal_that_answers_instead_is_named_in_the_failure():
    async def route(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_str(
            json.dumps({"type": "refused", "re": "script", "message": "script: not at home: Move home first"})
        )
        await ws.send_str(json.dumps({"type": "frame"}))
        await ws.close()
        return ws

    with pytest.raises(AssertionError, match=r"errors heard: refused: script: not at home: Move home first;"):
        run(_wait_for_recorded(route)(), timeout=30)


def test_a_stalled_event_loop_is_named_with_its_length():
    async def route(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await asyncio.sleep(0.5)  # (the client's watch has ticked)
        time.sleep(1.0)  # the hub and the client share the test's loop: a blocked handler is a stall
        await ws.close()
        return ws

    with pytest.raises(AssertionError) as e:
        run(_wait_for_recorded(route)(), timeout=30)
    said = re.search(r"longest stall: (\d+\.\d) s", str(e.value))
    assert said and float(said[1]) >= 0.7, str(e.value)
