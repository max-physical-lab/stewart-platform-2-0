"""The host's server: the pages, the live session and the recorded runs.

    uv run python -m host.server [port]        # default 8710, binds 127.0.0.1

- web/ as static files (index.html: the agent's page; control.html: the
  operator's; replay.html: recorded runs), with `Cache-Control: no-cache`:
  the browser revalidates every file (unchanged ones come back as 304), so
  an edited ES module or a rebuilt asset is picked up on reload;
- /ws: the live session (host/live.py), JSON both ways. It starts with the
  first page that connects and stops with the last one; every page sees the
  same machine (a session whose thread died is replaced by the next page).
  In: the session's commands; out: hello, frame, planned, error. Pages from
  another origin are refused (a web page elsewhere must not drive the
  machine); a page still busy with the last frame skips the next one;
- /runs/: the recorded runs (host/record.py writes design/out/runs/<name>.json
  and their list, index.json).
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import WSMsgType, web

from .live import Live

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
RUNS = ROOT / "design" / "out" / "runs"


@web.middleware
async def no_cache(request: web.Request, handler):
    resp = await handler(request)
    resp.headers["Cache-Control"] = "no-cache"
    return resp


class Session:
    """The live session and the pages watching it."""

    def __init__(self):
        self.live: Live | None = None
        self.pages: set[web.WebSocketResponse] = set()
        self.busy: set[web.WebSocketResponse] = set()  # pages still sending a frame
        self.lock = asyncio.Lock()

    def _emit(self, loop: asyncio.AbstractEventLoop):
        def emit(msg: dict) -> None:  # from the session thread
            loop.call_soon_threadsafe(self._broadcast, json.dumps(msg), msg.get("type") == "frame")
        return emit

    def _broadcast(self, text: str, frame: bool) -> None:
        for ws in list(self.pages):
            if not (frame and ws in self.busy):  # a slow page skips frames, never errors or plans
                asyncio.ensure_future(self._send(ws, text, frame))

    async def _send(self, ws: web.WebSocketResponse, text: str, frame: bool) -> None:
        if ws.closed:
            return
        if frame:
            self.busy.add(ws)
        try:
            await ws.send_str(text)
        except ConnectionError:
            pass  # the page left: its handler cleans up
        finally:
            if frame:
                self.busy.discard(ws)

    async def join(self, ws: web.WebSocketResponse) -> None:
        async with self.lock:
            loop = asyncio.get_running_loop()
            if self.live is not None and not self.live.thread.is_alive():  # died (fatal): start anew
                await loop.run_in_executor(None, self.live.stop)
                self.live = None
            if self.live is None:
                rig = json.loads((WEB / "assets" / "rig.json").read_text())
                self.live = await loop.run_in_executor(None, Live, rig, self._emit(loop))
                self.live.start()
            self.pages.add(ws)
        await ws.send_str(json.dumps(self.live.hello()))

    async def leave(self, ws: web.WebSocketResponse) -> None:
        async with self.lock:
            self.pages.discard(ws)
            self.busy.discard(ws)
            if not self.pages:
                await self.close()

    async def close(self) -> None:
        if self.live is not None:
            live, self.live = self.live, None
            await asyncio.get_running_loop().run_in_executor(None, live.stop)


SESSION = web.AppKey("session", Session)


async def socket(request: web.Request) -> web.WebSocketResponse:
    session = request.app[SESSION]
    origin = request.headers.get("Origin")
    if origin is not None and urlsplit(origin).netloc != request.host:
        raise web.HTTPForbidden(text=f"/ws: origin {origin} is not this server's")
    ws = web.WebSocketResponse(heartbeat=20)
    await ws.prepare(request)
    try:
        try:
            await session.join(ws)
        except Exception as e:  # noqa: BLE001 — the page is told why there is no session
            await ws.send_str(json.dumps({"type": "error", "message": f"no live session: {e}", "fatal": True}))
            raise
        async for msg in ws:
            if msg.type == WSMsgType.TEXT:
                try:
                    session.live.command(json.loads(msg.data))
                except json.JSONDecodeError as e:
                    await ws.send_str(json.dumps({"type": "error", "message": f"bad command: {e}"}))
    finally:
        await session.leave(ws)
    return ws


async def index(_request: web.Request) -> web.FileResponse:
    return web.FileResponse(WEB / "index.html")


def make_app() -> web.Application:
    app = web.Application(middlewares=[no_cache])
    app[SESSION] = Session()
    app.on_cleanup.append(lambda a: a[SESSION].close())
    app.router.add_get("/ws", socket)
    RUNS.mkdir(parents=True, exist_ok=True)
    app.router.add_static("/runs/", RUNS)
    app.router.add_get("/", index)
    app.router.add_static("/", WEB)
    return app


def main() -> None:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8710
    print(f"serving {WEB} at http://127.0.0.1:{port}/ (control: /control.html, replay: /replay.html)", flush=True)
    web.run_app(make_app(), host="127.0.0.1", port=port, print=None)


if __name__ == "__main__":
    main()
