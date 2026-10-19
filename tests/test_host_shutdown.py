"""The server's lifecycle (host/server.py Session): a session it lets go is
stopped whatever happens to the page that let it go, and none starts once
the server is going (tests/conftest.py fails a test that leaves a session
thread running: it would step a plant under every later test)."""

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from host import warming
from host.server import Session


def test_a_stop_survives_its_waiter_being_cancelled():
    stopped = threading.Event()

    class Live:  # a session let go: only its stop matters
        thread = threading.Thread(target=lambda: None)  # never started: not alive, nothing kept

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
        closing.cancel()  # its waiter cancelled (unshielded: the queued stop with it)
        await asyncio.sleep(0.05)
        busy.set()
        assert s.live is None
    asyncio.run(go())  # the executor shuts down: what is still queued runs
    assert stopped.is_set()


def test_a_session_built_while_the_server_goes_is_never_started(monkeypatch):
    built = []
    entered = threading.Event()

    class Live:  # seconds to build, as the real one
        def __init__(self, *_a, **_k):
            entered.set()
            time.sleep(0.3)
            self.started = self.stopped = False
            built.append(self)

        def start(self):
            self.started = True

        def stop(self):
            self.stopped = True

    monkeypatch.setattr(warming, "Live", Live)  # the session is built there (host/warming.py build)

    async def go():
        s = Session()
        joining = asyncio.ensure_future(s.join(None, None))  # a page: its session being built
        await asyncio.get_running_loop().run_in_executor(None, entered.wait, 10)  # the build is under way (not a sleep's bet)
        await s.shutdown()  # the server goes meanwhile (waits for the lock the build holds)
        with pytest.raises(RuntimeError, match="shutting down"):
            await joining
        assert s.live is None
    asyncio.run(go())
    assert len(built) == 1 and not built[0].started and built[0].stopped  # let go, never run
