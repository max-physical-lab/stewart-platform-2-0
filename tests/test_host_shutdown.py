"""The server's lifecycle (host/server.py Session): a session it lets go is
stopped whatever happens to the page that let it go, and none starts once
the server is going (tests/conftest.py fails a test that leaves a session
thread running: it would step a plant under every later test)."""

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, cast

import pytest

from hwc.serve.app import Hub

from host.session import machsel
from host import server
from host.served import reallive


def hub() -> Hub:
    """The server's hub, without a server (the machine's session: host/served/reallive.py)."""
    return Hub(server.config(machsel.MachineSpec()))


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
        s = hub()
        s.live = cast("Any", Live())  # a fake: only its stop matters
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

    monkeypatch.setattr(reallive, "build", lambda *a, **k: Live())  # the session is built there (host/server.py config)

    async def go():
        s = hub()
        joining = asyncio.ensure_future(s.join(cast("Any", None), None))  # a page: its session being built
        await asyncio.get_running_loop().run_in_executor(None, entered.wait, 10)  # the build is under way (not a sleep's bet)
        await s.shutdown()  # the server goes meanwhile (waits for the lock the build holds)
        with pytest.raises(RuntimeError, match="shutting down"):
            await joining
        assert s.live is None
    asyncio.run(go())
    assert len(built) == 1 and not built[0].started and built[0].stopped  # let go, never run


def test_the_server_going_closes_every_page_and_a_silent_one_is_not_waited_on(monkeypatch):
    """host/server.py going (on_shutdown): GOING_AWAY to every page, so its handler ends and the
    cleanup keeps the session within SHUTDOWN (open pages once held the shutdown past launchd's kill)."""
    from aiohttp import WSCloseCode

    from hwc.serve.app import HUB
    closed = []

    class Page:
        def __init__(self, silent=False):
            self.silent = silent

        async def close(self, code, message):
            closed.append(code)
            if self.silent:  # a page gone without a word: its close is never answered
                await asyncio.sleep(60)

    async def go():
        app = server.make_app()
        s = app[HUB]
        s.config.shutdown = 0.4
        s.pages = cast("dict[Any, Any]", {Page(): (1, None), Page(silent=True): (2, None)})  # fakes
        s.warming.pages.add(cast("Any", Page()))  # waiting for its hello
        t = time.perf_counter()
        app.freeze()
        await app.shutdown()  # on_shutdown
        assert time.perf_counter() - t < 10 and s.down  # a hang guard: far under the silent page's 60 s sleep
    asyncio.run(go())
    assert closed == [WSCloseCode.GOING_AWAY] * 3
