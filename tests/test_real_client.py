"""host/client (the package) against the real server on the emulated G474 (no serial device is opened): the synchronous client is a page of the
hub like any other, so its calls go through the ws and the lease. Its calls block, so they run off the server's loop."""

import asyncio
import time

import pytest

from host import client as hc
from host.client import cli
from hwc.serve import lease as hwc_lease

from tests.waiting import Budget, holds_within
from tests.realws import emu_server, run


def client_url(c) -> str:
    return f"http://127.0.0.1:{c.port}"


async def off_loop(fn, *a, **kw):
    return await asyncio.to_thread(fn, *a, **kw)


async def enable_when_allowed(cl, timeout: float = 120.0) -> None:
    """Enable a booted emulator once the hub says it may: the host brakes the machine it finds on at connect, and the G474 refuses an Enable
    while the plate still settles from that ("the platform is moving", #378: a test that asked at a fixed moment was refused on a loaded
    computer). The frame's power_can.enable says when; a refusal that still lands (the frame is a moment old) asks again."""
    budget = Budget(timeout)  # (awake wall time: tests/waiting.py)
    while True:
        await off_loop(lambda: cl.wait_for(lambda f: (f.get("power_can") or {}).get("enable") is None, timeout))
        try:
            return await off_loop(cl.power, "enable", 30.0)
        except hc.Refused as e:
            if "moving" not in str(e) or budget.out():
                raise
            await asyncio.sleep(0.2)


async def move_home(cl, live, timeout: float = 240.0) -> None:
    """A booted emulator rests at pose 0; a routine starts from the motion space's home: take the Move there (certified, its own command) and wait for it to land
    (the plate at home, nothing driving)."""
    from host.served import realscripts

    p = live.session.ready()[0]
    await off_loop(cl.move, list(p.home), 1.0)
    end = asyncio.get_running_loop().time() + timeout
    while realscripts.at_home(live.session) is not None or live.started_by is not None:
        if asyncio.get_running_loop().time() > end:
            raise TimeoutError(f"the plate did not reach home: {realscripts.at_home(live.session)}")
        await asyncio.sleep(0.2)


def test_a_client_watches_claims_commands_and_is_refused_like_a_page():
    async def go():
        async with emu_server() as (c, hub, live):
            cl = await off_loop(hc.Client, client_url(c))
            try:
                assert cl.hello()["machine"] == "emu" and cl.you is not None
                f = await off_loop(cl.frame, True)
                assert f["driver"] is None and f["host"]["power"]["state"] in ("off", "stopped", "booting")
                other = await off_loop(hc.Client, client_url(c))
                try:  # watching is everyone's, commanding is the lease's: another page that holds it refuses this one
                    await off_loop(other.claim)
                    with pytest.raises(hc.Refused, match="has control"):
                        await off_loop(cl.mode, "idle")
                finally:
                    await off_loop(other.close)
                await until_free(hub)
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
            a = await off_loop(hc.Client, client_url(c))
            b = await off_loop(hc.Client, client_url(c))
            taken = []  # the server's takes of a's page: its claim, then each renewal (the lease is taken or renewed by a take)
            take = hub.lease.take

            def counted(page, msg):
                take(page, msg)
                if page == a.you:
                    taken.append(page)

            hub.lease.take = counted
            try:
                await off_loop(a.claim)
                with pytest.raises(hc.Refused):
                    await off_loop(b.claim)
                hub.lease.last -= hwc_lease.LEASE - 1.5  # 1.5 s short of the lease running out: only a's renewal moves it on
                seen = len(taken)
                # Two renewals reach the server: one every ~1.3 s (a.renew 1.0 s + the 0.3 s settle in host/client/api.py `_renew`). The bound
                # is the lease's own: a live page silent for LEASE s has lost it (hwc.serve.lease), so this waits for what the lease
                # promises, not for a phase the loop may be slower than on a loaded computer.
                assert await off_loop(holds_within, lambda: len(taken) >= seen + 2, hwc_lease.LEASE)
                assert hub.lease.holder == a.you and a.lost is None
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
            cl = await off_loop(hc.Client, client_url(c))
            try:
                live.end.die("the test says so")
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


def test_power_stop_does_not_claim():
    """A holds the lease; B's `power stop` (the CLI's, free) goes without a claim: no lease change, no claim sent (host/client/cli.py)."""

    async def go():
        async with emu_server() as (c, hub, live):
            a = await off_loop(hc.Client, client_url(c))
            claims = []
            real_claim = hc.Client.claim
            hc.Client.claim = lambda self, *x, **k: claims.append(self) or real_claim(self, *x, **k)
            try:
                await off_loop(real_claim, a)
                with pytest.raises(SystemExit):  # (the cold machine's G474 refuses the Stop itself: a refusal, not the lease's)
                    await off_loop(cli.main, ["--hub", client_url(c), "power", "stop"])
                assert claims == [] and hub.lease.holder == a.you
            finally:
                hc.Client.claim = real_claim
                await off_loop(a.close)

    run(go())


def test_claim_on_sim():
    """The simulated hub takes a claim the same way: "claimed", and the frame's driver is the client."""

    async def go():
        from aiohttp.test_utils import TestServer

        from host.server import make_app

        server = TestServer(make_app(prewarm=True))
        await server.start_server()
        try:
            cl = await off_loop(hc.Client, f"http://127.0.0.1:{server.port}", 120.0)
            try:
                await off_loop(cl.claim)
                assert (await off_loop(cl.frame, True))["driver"] == cl.you
                assert (await off_loop(cl.frame))["lease"]["holder"] == cl.you
            finally:
                await off_loop(cl.close)
        finally:
            await server.close()

    run(go())
