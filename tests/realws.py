"""What the real-machine session's tests share (tests/test_real_server.py, test_real_safety.py): ws helpers and the emulated server."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import time

from aiohttp.test_utils import TestClient, TestServer

from host import machsel, reallive
from host.server import make_app
from hwc.serve.app import HUB

SCALE = float(os.environ.get("SP2_EMU_SCALE", "0.25"))  # link s per wall s (the emulator keeps up on a loaded computer)


async def next_msg(ws, kind, timeout=30.0, has=None, **want):
    """The next message of `kind` with these fields (and `has` in its message) on the socket; AssertionError after `timeout` s (aiohttp's own
    receive timeout does not end a wait for a message that never comes: a test must not hang)."""
    async def read():
        while True:
            m = json.loads((await ws.receive()).data)
            if m.get("type") == kind and all(m.get(k) == v for k, v in want.items()) and (has is None or has in m.get("message", "")):
                return m
    try:
        return await asyncio.wait_for(read(), timeout)
    except TimeoutError:
        raise AssertionError(f"no {kind} {want or ''}{has or ''} within {timeout:g} s") from None


def run(coro, timeout=150.0):
    """A test's coroutine to its end, or a failure after `timeout` s (a hang in the server's cleanup is a failure, not a stuck lane)."""
    async def bounded():
        return await asyncio.wait_for(coro, timeout)
    return asyncio.run(bounded())


async def until(pred, timeout=10.0):
    end = asyncio.get_running_loop().time() + timeout
    while not pred():
        assert asyncio.get_running_loop().time() < end, "timed out"
        await asyncio.sleep(0.02)


@contextlib.asynccontextmanager
async def emu_server():
    """(client, hub, the RealLive once built) of the server on `--machine emu`, through its own app."""
    app = make_app(prewarm=True, machine=machsel.parse("emu"), scale=SCALE)
    async with TestClient(TestServer(app)) as c:
        hub = app[HUB]
        ws = await c.ws_connect("/ws")  # the first page waits for the build; it is the caller's `warm`
        await next_msg(ws, "hello", 120)
        await ws.close()
        assert isinstance(hub.live, reallive.RealLive)
        yield c, hub, hub.live


class SlowEnable:
    """machine.power with `slow` (Enable) waiting `secs` first, before it is written (a reply that does not come: REPLY_TIMEOUT is 0.5 s),
    or raising `boom`. `calls` is every action in the order it was called."""

    def __init__(self, machine, secs=0.0, boom: Exception | None = None, slow: str = "enable"):
        self.m, self.secs, self.boom, self.slow, self.calls, self.entered = machine, secs, boom, slow, [], False
        self.real = machine.power
        machine.power = self

    def __call__(self, action, *args):
        self.calls.append(action)
        if action == self.slow:
            self.entered = True
            if self.boom is not None:
                raise self.boom
            time.sleep(self.secs)
        return self.real(action, *args)
