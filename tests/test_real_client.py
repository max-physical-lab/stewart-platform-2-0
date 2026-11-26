"""host/client.py against the real server on the emulated G474 (no serial device is opened): the synchronous client is a page of the
hub like any other, so its calls go through the ws and the lease. Its calls block, so they run off the server's loop."""

import asyncio
import time

import pytest

from host import client as hc
from hwc.serve import lease as hwc_lease

from tests.realws import emu_server, run


def _url(c) -> str:
    return f"http://127.0.0.1:{c.port}"


async def off_loop(fn, *a, **kw):
    return await asyncio.to_thread(fn, *a, **kw)


def test_a_client_watches_claims_commands_and_is_refused_like_a_page():
    async def go():
        async with emu_server() as (c, hub, live):
            cl = await off_loop(hc.Client, _url(c))
            try:
                assert cl.hello()["machine"] == "emu" and cl.you is not None
                f = await off_loop(cl.frame, True)
                assert f["driver"] is None and f["host"]["power"]["state"] in ("off", "stopped", "booting")
                with pytest.raises(hc.Refused, match="read-only until it claims"):  # watching is everyone's, commanding is the lease's
                    await off_loop(cl.mode, "idle")
                await off_loop(cl.claim)
                assert hub.lease.holder == cl.you
                with pytest.raises(hc.Refused) as e:  # the cold machine's G474 refuses a Stop: the refusal is the client's too
                    await off_loop(cl.power, "stop")
                assert e.value.re == "power"
                await off_loop(cl.power, "enable")  # waits for the state it is for
                assert (await off_loop(cl.frame, True))["host"]["power"]["state"] == "on"
                await off_loop(cl.mode, "idle")  # a leader's command goes
                assert await off_loop(cl.wait, "on", 2.0) and not await off_loop(cl.wait, "fault", 0.3)
                await off_loop(cl.power, "stop")
                assert await off_loop(cl.wait, "stopped", 5.0)
            finally:
                await off_loop(cl.close)
            await until_free(hub)
    run(go())


async def until_free(hub, timeout=5.0):
    end = time.monotonic() + timeout
    while hub.lease.holder is not None:  # a client that leaves lets the lease go
        assert time.monotonic() < end, "the lease was not let go"
        await asyncio.sleep(0.05)


def test_the_lease_is_renewed_and_a_second_client_is_refused_while_it_is_held():
    async def go():
        async with emu_server() as (c, hub, live):
            a = await off_loop(hc.Client, _url(c))
            b = await off_loop(hc.Client, _url(c))
            try:
                await off_loop(a.claim)
                with pytest.raises(hc.Refused):
                    await off_loop(b.claim)
                hub.lease.last -= hwc_lease.LEASE - 1.5  # 1.5 s short of the lease running out: only a's renewal keeps it
                await asyncio.sleep(2.2)
                assert hub.lease.holder == a.you and hub.lease.last > time.monotonic() - 1.6 and a.lost is None
                await off_loop(a.close)  # leaves: b takes it
                await off_loop(b.claim)
                assert hub.lease.holder == b.you
            finally:
                await off_loop(b.close)
                await off_loop(a.close)
    run(go())


def test_a_dead_server_raises_in_what_waits():
    async def go():
        async with emu_server() as (c, hub, live):
            cl = await off_loop(hc.Client, _url(c))
            try:
                live._die("the test says so")
                with pytest.raises(RuntimeError, match="host is gone"):
                    await off_loop(cl.wait, "never", 10.0)
            finally:
                await off_loop(cl.close)
    run(go())


def test_a_server_that_never_says_hello_is_a_timeout_not_an_assertion_later():
    from aiohttp import web
    from aiohttp.test_utils import TestServer

    async def silent(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await asyncio.sleep(5)
        return ws

    async def go():
        app = web.Application()
        app.add_routes([web.get("/ws", silent)])
        async with TestServer(app) as srv:
            with pytest.raises(TimeoutError, match="no hello"):
                await off_loop(hc.Client, f"http://127.0.0.1:{srv.port}", 0.5)
    run(go(), 30)
