"""GET /ws/monitor: the real machine's frames for the monitor page (web/index.html), relayed by whichever hub serves the page, one way.

The page cannot reach the real hub itself (another port is another origin: hwc.serve.access refuses it, host/tools/hubs.py), so this
server asks it, server to server, as /api/hubs does: one websocket to the real hub's /ws (deploy/ops.json `real`), opened while at
least one monitor page is connected and closed when the last one goes (no monitor: no load on the real hub). Read-only by construction:
what a monitor page sends is dropped here and nothing is ever sent upstream, so no command can reach the machine through it.

Out to each page, in order: `{type: "monitor", state, why, source}` (the upstream's state, on every change: "connecting" until its hello
came, "up" from then, "down" once lost or stopped), the real hub's latest hello, then its frames. A page that falls behind gets the newest
frame, never a queue of old ones (as hwc.serve skips frames to a slow page); a message the real hub addressed to one page (`to`: a refusal,
a fresh hello for the relay's own connection), and one that is not JSON, is not relayed. The upstream lost, its hello and frame are dropped
(a page joining meanwhile is told it is down, not shown the last one). The real hub counts the relay as one page of its own (hwc.serve: an
agent page, no lease): it keeps its frames coming, and nothing there decides on its pages' count."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import Literal

import aiohttp
from aiohttp import web

from .hubs import ENDPOINTS, table

BACKOFF = (1.0, 5.0)  # s: the first wait after the upstream fails, and the longest
FeedState = Literal[
    "connecting", "up", "down"
]  # the feed's own states (web/monitor/view.js FEED: connecting, hub_down; up shows the machine)


def source(path: Path = ENDPOINTS) -> str:
    """The real hub's websocket URL (the `real` service of deploy/ops.json)."""
    rows = [r for r in table(path) if r["name"] == "real"]  # (no `view` key since the BOTH view went, 396916500)
    if not rows:
        raise RuntimeError(f"{path}: no `real` service: the monitor has no machine to watch")
    return rows[0]["origin"].replace("http://", "ws://", 1) + "/ws"


FRAME = '{"type": "frame"'  # how hwc.serve writes a frame (json.dumps of a dict whose first key is `type`): told apart without decoding it
MAX_MSG = 64 << 20  # bytes: the largest upstream message taken (a hello carries the robot's scene)


class Relay:
    """The real hub's feed, fanned out to the monitor pages connected here. `url`: the upstream /ws."""

    def __init__(self, url: str, backoff: tuple[float, float] = BACKOFF):
        self.url, self.backoff = url, backoff
        self.pages = 0
        self.status = self._status("connecting", None)
        self.hello: str | None = None
        self.frame: str | None = None
        self.n = 0  # bumped on every change of status, hello or frame
        self.changed = asyncio.Condition()
        self.task: asyncio.Task | None = None

    def _status(self, state: FeedState, why: str | None) -> str:
        return json.dumps({"type": "monitor", "state": state, "why": why, "source": self.url})

    async def _set(self, **kw) -> None:
        for k, v in kw.items():
            setattr(self, k, v)
        async with self.changed:
            self.n += 1
            self.changed.notify_all()

    async def _upstream(self) -> None:
        """Until cancelled: connected, the real hub's messages taken; lost, said and retried after the backoff. Nothing is ever sent."""
        wait = self.backoff[0]
        while True:
            why = "the real hub closed the connection"
            try:
                async with (
                    aiohttp.ClientSession() as s,
                    s.ws_connect(self.url, max_msg_size=MAX_MSG, heartbeat=10.0) as ws,
                ):
                    await self._set(status=self._status("connecting", "connected: waiting for the real hub's hello"))
                    async for m in ws:
                        if m.type == aiohttp.WSMsgType.TEXT and await self._take(m.data):
                            wait = self.backoff[0]
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 (any failure is the feed's state, said to the pages; the relay retries)
                why = f"the real hub does not answer ({type(e).__name__}: {e})"
            await self._set(status=self._status("down", why), hello=None, frame=None)
            await asyncio.sleep(wait)
            wait = min(wait * 2, self.backoff[1])

    async def _take(self, text: str) -> bool:
        """One upstream message -> whether it was the machine's (a hello or a frame); anything else is dropped."""
        if text.startswith(FRAME):
            await self._set(frame=text)
            return True
        try:
            msg = json.loads(text)
        except ValueError:
            return False
        if not isinstance(msg, dict) or msg.get("to") is not None:
            return False  # one page's (the relay's own connection): not the machine's state
        if msg.get("type") == "frame":
            await self._set(frame=text)
        elif msg.get("type") == "hello":
            await self._set(hello=text, status=self._status("up", None))
        elif msg.get("type") == "error":
            await self._set(status=self._status("down", str(msg.get("message") or "the real hub's session stopped")))
            return False
        else:
            return False
        return True

    async def serve(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=10.0)
        await ws.prepare(request)
        self.pages += 1
        if self.task is None:
            self.task = asyncio.create_task(self._upstream())
        writer = asyncio.create_task(self._write(ws))
        try:
            async for _ in ws:  # read-only: what a page sends is dropped
                pass
        finally:
            self.pages -= 1
            writer.cancel()
            if self.pages == 0 and self.task is not None:
                task, self.task = (
                    self.task,
                    None,
                )  # (taken before any await: a page that comes meanwhile starts its own upstream)
                self.hello, self.frame, self.status = None, None, self._status("connecting", None)
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            with contextlib.suppress(asyncio.CancelledError):
                await writer
        return ws

    async def _write(self, ws: web.WebSocketResponse) -> None:
        """The latest status, hello and frame to one page, each when it changed (a slow page skips frames). Ends with the page."""
        sent: dict[str, str | None] = {"status": None, "hello": None, "frame": None}
        seen = -1
        try:
            while not ws.closed:
                async with self.changed:
                    await self.changed.wait_for(lambda last=seen: self.n != last)
                    seen = self.n
                for key, text in (("status", self.status), ("hello", self.hello), ("frame", self.frame)):
                    if text is None:  # dropped (the upstream lost): the next one is sent even if it is the same text
                        sent[key] = None
                    elif text != sent[key]:
                        await ws.send_str(text)
                        sent[key] = text
        except (ConnectionError, RuntimeError):
            await ws.close()  # (the page's socket went: its reader ends, and serve's finally counts it out)


def handler(url: str | Callable[[], str] = source, backoff: tuple[float, float] = BACKOFF) -> Callable:
    """The GET /ws/monitor handler (host/server.py registers it): one Relay per server, made on the first page."""
    relay: list[Relay] = []

    async def serve(request: web.Request) -> web.WebSocketResponse:
        if not relay:
            relay.append(Relay(url() if callable(url) else url, backoff))
        return await relay[0].serve(request)

    return serve
