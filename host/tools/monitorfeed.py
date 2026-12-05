"""GET /ws/monitor: the real machine's frames for the monitor page (web/index.html), relayed by whichever hub serves the page, one way.

The page cannot reach the real hub itself (another port is another origin: hwc.serve.access refuses it, host/tools/hubs.py), so this
server asks it, server to server, as /api/hubs does: one websocket to the real hub's /ws (deploy/endpoints.json `real`), opened while at
least one monitor page is connected and closed when the last one goes (no monitor: no load on the real hub). Read-only by construction:
what a monitor page sends is dropped here and nothing is ever sent upstream, so no command can reach the machine through it.

Out to each page, in order: `{type: "monitor", up, why, source}` (the upstream's state, on every change), the real hub's latest hello,
then its frames. A page that falls behind gets the newest frame, never a queue of old ones (as hwc.serve skips frames to a slow page);
a message the real hub addressed to one page (`to`: a refusal, a fresh hello for the relay's own connection) is not relayed."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import Callable
from pathlib import Path

import aiohttp
from aiohttp import web

from .hubs import ENDPOINTS, table

BACKOFF = (1.0, 5.0)  # s: the first wait after the upstream fails, and the longest


def source(path: Path = ENDPOINTS) -> str:
    """The real hub's websocket URL (the `real` service of deploy/endpoints.json)."""
    row = next(r for r in table(path) if r["name"] == "real" and r["view"] is None)
    return row["origin"].replace("http://", "ws://", 1) + "/ws"


class Relay:
    """The real hub's feed, fanned out to the monitor pages connected here. `url`: the upstream /ws."""

    def __init__(self, url: str, backoff: tuple[float, float] = BACKOFF):
        self.url, self.backoff = url, backoff
        self.pages = 0
        self.status: dict = {"type": "monitor", "up": False, "why": "connecting", "source": url}
        self.hello: str | None = None
        self.frame: str | None = None
        self.n = 0  # bumped on every change of status, hello or frame
        self.changed = asyncio.Condition()
        self.task: asyncio.Task | None = None

    async def _set(self, **kw) -> None:
        for k, v in kw.items():
            setattr(self, k, v)
        async with self.changed:
            self.n += 1
            self.changed.notify_all()

    async def _upstream(self) -> None:
        wait = self.backoff[0]
        while True:
            try:
                async with aiohttp.ClientSession() as s, s.ws_connect(self.url, max_msg_size=0, heartbeat=10.0) as ws:
                    await self._set(status={**self.status, "up": True, "why": None})
                    wait = self.backoff[0]
                    async for m in ws:
                        if m.type != aiohttp.WSMsgType.TEXT:
                            continue
                        await self._take(m.data)
                why = "the real hub closed the connection"
            except (aiohttp.ClientError, OSError, asyncio.TimeoutError) as e:
                why = f"the real hub does not answer ({type(e).__name__})"
            await self._set(status={**self.status, "up": False, "why": why}, frame=None)
            await asyncio.sleep(wait)
            wait = min(wait * 2, self.backoff[1])

    async def _take(self, text: str) -> None:
        msg = json.loads(text)
        if msg.get("type") == "frame":
            await self._set(frame=text)
            return
        if msg.get("to") is not None:
            return  # one page's (the relay's own connection): not the machine's state
        if msg.get("type") == "hello":
            await self._set(hello=text)
        elif msg.get("type") in ("warming", "error"):
            await self._set(status={**self.status, "up": msg["type"] == "warming", "why": msg.get("message") or "the real hub is starting"})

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
            writer.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await writer
            self.pages -= 1
            if self.pages == 0 and self.task is not None:
                self.task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await self.task
                self.task, self.hello, self.frame = None, None, None
                self.status = {**self.status, "up": False, "why": "connecting"}
        return ws

    async def _write(self, ws: web.WebSocketResponse) -> None:
        sent: dict[str, str | None] = {"status": None, "hello": None, "frame": None}
        seen = -1
        while not ws.closed:
            async with self.changed:
                await self.changed.wait_for(lambda last=seen: self.n != last)
                seen = self.n
            for key, text in (("status", json.dumps(self.status)), ("hello", self.hello), ("frame", self.frame)):
                if text is not None and text != sent[key]:
                    await ws.send_str(text)
                    sent[key] = text


def handler(url: str | Callable[[], str] = source, backoff: tuple[float, float] = BACKOFF) -> Callable:
    """The GET /ws/monitor handler (host/server.py registers it): one Relay per server, made on the first page."""
    relay: list[Relay] = []

    async def serve(request: web.Request) -> web.WebSocketResponse:
        if not relay:
            relay.append(Relay(url() if callable(url) else url, backoff))
        return await relay[0].serve(request)

    return serve
