"""The server's lifecycle (host/server.py Session): a session it lets go is
stopped whatever happens to the page that let it go, and none starts once
the server is going (tests/conftest.py fails a test that leaves a session
thread running: it would step a plant under every later test)."""

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor

from aiohttp.test_utils import TestClient, TestServer

from host.server import Session, make_app


def test_a_stop_survives_its_waiter_being_cancelled():
    stopped = threading.Event()

    class Live:  # a session let go: only its stop matters
        def stop(self):
            stopped.set()

    async def go():
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(1))
        busy = threading.Event()
        loop.run_in_executor(None, busy.wait)  # the one worker is taken: the stop queues behind it
        s = Session()
        s.live = Live()
        closing = asyncio.ensure_future(s.close())
        await asyncio.sleep(0.05)
        closing.cancel()  # the page's handler cancelled as the server goes (unshielded: the queued stop with it)
        await asyncio.sleep(0.05)
        busy.set()
        assert s.live is None
    asyncio.run(go())  # the executor shuts down: what is still queued runs
    assert stopped.is_set()


def test_a_session_built_while_the_server_goes_is_never_started():
    async def go():
        async with TestClient(TestServer(make_app())) as c:
            await c.ws_connect("/ws")
            await asyncio.sleep(0.5)  # its session is being built (seconds): the page and the server go first
    asyncio.run(go())
