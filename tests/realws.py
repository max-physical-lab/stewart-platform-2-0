"""What the real-machine session's tests share (tests/test_real_server.py, test_real_safety.py): ws helpers and the emulated server."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import time

import aiohttp
import numpy as np
from aiohttp.test_utils import TestClient, TestServer

from host import machsel, reallive
from host.realsession import Session
from host.server import make_app
from hwc.serve.app import HUB

SCALE = float(os.environ.get("SP2_EMU_SCALE", "0.25"))  # link s per wall s (the emulator keeps up on a loaded computer)


async def next_msg(ws, kind, timeout=30.0, has=None, **want):
    """The next message of `kind` with these fields (and `has` in its message) on the socket; AssertionError after `timeout` s (aiohttp's own
    receive timeout does not end a wait for a message that never comes: a test must not hang)."""
    async def read():
        reason = "no message yet"  # the server's last text message: what it said before the socket ended
        while True:
            f = await ws.receive()
            if f.type != aiohttp.WSMsgType.TEXT:  # a close frame's data is its code (an int): the socket ended before the message came
                raise AssertionError(f"the socket closed (code {f.data}) before {kind} {want or ''}: the server's last message: {reason}")
            m = json.loads(f.data)
            if m.get("type") == kind and all(m.get(k) == v for k, v in want.items()) and (has is None or has in m.get("message", "")):
                return m
            if m.get("type") == "error" and m.get("fatal") and kind != "error":  # the hub stops: no live session (its build failed)
                raise AssertionError(f"the server stopped before {kind}: {m.get('message')}")
            reason = m.get("message", m.get("type"))
    try:
        return await asyncio.wait_for(read(), timeout)
    except TimeoutError:
        raise AssertionError(f"no {kind} {want or ''}{has or ''} within {timeout:g} s") from None


async def frame_where(ws, pred, timeout=30.0) -> dict:
    """The first frame on the socket for which `pred(frame)` holds; AssertionError after `timeout` s naming the last other message (a
    refusal, an error: why it never came). A test that waited with `until` (reading nothing) has frames from before queued: the server
    skips frames only past its own backlog (hwc.serve.app BACKLOG), and on one computer the socket's buffers hold hundreds first, so
    `next_msg(ws, "frame")` after a wait is a frame from back then, not the machine now (`fresh` for a frame made from now on)."""
    said = "nothing"

    async def read():
        nonlocal said
        while True:
            f = await ws.receive()
            if f.type != aiohttp.WSMsgType.TEXT:
                raise AssertionError(f"the socket closed (code {f.data}) before the frame: the server's last message: {said}")
            m = json.loads(f.data)
            if m.get("type") == "frame":
                if pred(m):
                    return m
            else:
                said = json.dumps(m)[:300]
    try:
        return await asyncio.wait_for(read(), timeout)
    except TimeoutError:
        raise AssertionError(f"no frame where {getattr(pred, '__name__', pred)} within {timeout:g} s; the last other message: {said}") from None


def fresh(m: dict, since: float) -> bool:
    """Whether frame `m` was made at or after `since` (time.perf_counter() in this process: the server is in it)."""
    return m.get("w", -1.0) >= since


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
async def emu_server(booted: bool = False, camera: str | None = None):
    """(client, hub, the RealLive once built) of the server on `--machine emu`, through its own app. `booted`: the emulated machine starts
    on at home (host/emulator.py --booted): a cold one rests on its blocks, outside the motion space, where a script has no way home."""
    app = make_app(prewarm=True, machine=machsel.parse("emu"), scale=SCALE)
    real = Session.open.__func__
    if booted or camera:
        extra: dict = {"emu": {"booted": True, "seed": 3}} if booted else {}
        if camera:
            extra["camera"] = camera
        Session.open = classmethod(lambda cls, *a, **k: real(cls, *a, **{**k, **extra}))  # pyright: ignore[reportAttributeAccessIssue] -- a test patch of the classmethod
    try:
        async with _served(app) as got:
            yield got
    finally:
        Session.open = classmethod(real)  # pyright: ignore[reportAttributeAccessIssue] -- the patch undone


@contextlib.asynccontextmanager
async def _served(app):
    async with TestClient(TestServer(app)) as c:
        hub = app[HUB]
        ws = await c.ws_connect("/ws")  # the first page waits for the build; it is the caller's `warm`
        await next_msg(ws, "hello", 120)
        await ws.close()
        assert isinstance(hub.live, reallive.RealLive)
        h = hub.live.session.host  # the emulated machine boots (walks to its first reads) while the page is up: a command before that is refused
        await until(lambda: h.enc is not None and np.isfinite(h.enc.q).all(), 60)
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
