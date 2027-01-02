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
from tests.waiting import wait_until_async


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
        # close() lets the session go and queues its stop on the busy worker in the same step: then s.live is None
        await wait_until_async(lambda: s.live is None, what="the session let go")
        closing.cancel()  # its waiter cancelled (unshielded: the queued stop with it)
        with pytest.raises(asyncio.CancelledError):
            await closing
        busy.set()
        assert s.live is None

    asyncio.run(go())  # the executor shuts down: what is still queued runs
    assert stopped.is_set()


def test_a_session_built_while_the_server_goes_is_never_started(monkeypatch):
    built = []
    entered = threading.Event()
    release = threading.Event()

    class Live:  # built slowly, as the real one: until the test lets it finish
        def __init__(self, *_a, **_k):
            entered.set()
            release.wait(10)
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
        await asyncio.get_running_loop().run_in_executor(
            None, entered.wait, 10
        )  # the build is under way (not a sleep's bet)
        going = asyncio.ensure_future(
            s.shutdown()
        )  # the server goes meanwhile: it sets `down`, then waits for the lock the build holds
        await wait_until_async(lambda: s.down, what="the server going")
        release.set()  # the build finishes; the session is let go, never started
        await asyncio.wait_for(going, 10)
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
        app.freeze()
        await asyncio.wait_for(
            app.shutdown(), 10
        )  # on_shutdown; a hang guard: the silent page's close would hold it 60 s
        assert s.down

    asyncio.run(go())
    assert closed == [WSCloseCode.GOING_AWAY] * 3


def test_a_build_that_outlasts_the_switch_window_prints_its_stacks(monkeypatch, capfd):
    """A hub once built no session for 88 s and was rolled back with nothing to say where it stood (#2280)."""

    def stuck_build(*_args):
        time.sleep(0.5)

    monkeypatch.setattr(server.reallive, "build", stuck_build)
    monkeypatch.setattr(server, "BUILD_STACKS_S", 0.1)
    server.config(machsel.MachineSpec()).build(lambda _frame: None)
    assert "stuck_build" in capfd.readouterr().err
