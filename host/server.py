"""The host's server: the pages, the live session and the recorded runs.

    uv run python -m host.server [port] [addr]   # default 8710 on 127.0.0.1; felix's deploy: its Tailscale IP

- web/ as static files (index.html: the agent's page; control.html: the
  operator's; replay.html: recorded runs), with `Cache-Control: no-cache`:
  the browser revalidates every file (unchanged ones come back as 304), so
  an edited ES module or a rebuilt asset is picked up on reload; large
  build products under /assets/ gzipped (host/gzipped.py: model.glb 37 → 15.8 MB);
- /ws: the live session (host/live.py), JSON both ways. It is built when
  the server starts (a cold build takes 5–20 s: the machine's falls, the
  motion space) and parks while no page is connected (a reload finds it
  as it was; host/gate.py, ~0 CPU), or while the user paused it; parked or
  stopped, it is written to disk and a restarted server goes on from it
  (host/snapshot.py: same code and assets only, else a cold build); every page sees the same machine (a session whose thread died
  is replaced by the next page).
  In: the session's commands; out: hello (with `you`, this page's id), frame,
  error, and to the page that sent a command only, refused or planned
  (host/live.py routes them with `to`). Only this
  computer's pages are served (Host and Origin checked: a web page
  elsewhere must not drive the machine), and, bound to an address (felix's
  deploy: its Tailscale IP), pages that reach it by that literal address (a
  DNS-rebound page names a host, never the bare IP); a page whose connection is backed
  up skips frames; a fatal error closes every page's socket, and the pages
  reconnect to a new session;
- /api/: the pages' geometry questions (host/inspect.py: the collision
  report, a joint turned alone, the heat field), answered by space/; the
  joints at a pose (host/place.py: the pages run no IK, they draw from
  joints); the agent page's simulated runs (host/simulate.py: a script on the plant);
- /runs/: the recorded runs (host/record.py writes design/out/runs/<name>.json
  and their list, index.json).
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import WSCloseCode, WSMsgType, web

from . import gzipped, inspect, place, qos, report, simulate, snapshot
from .live import Live

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
RUNS = ROOT / "design" / "out" / "runs"
LOCAL = {"127.0.0.1", "localhost", "::1"}  # names this computer's pages reach the server by
HEARTBEAT = 10.0  # s between pings to a page; one unanswered for half that drops it (gone silently: WiFi, sleep)
BACKLOG = 6144  # bytes queued to a page past which it skips frames: ~7 deflated Balance frames (docs/architecture.md)


@web.middleware
async def no_cache(request: web.Request, handler):
    resp = await handler(request)
    resp.headers["Cache-Control"] = "no-cache"
    return resp


class Session:
    """The live session and the pages watching it (page -> (id, its transport))."""

    def __init__(self, keep: Path | None = None):
        self.keep = keep  # where the session is kept across restarts (host/snapshot.py), or nowhere
        self.live: Live | None = None
        self.pages: dict[web.WebSocketResponse, tuple[int, asyncio.Transport | None]] = {}
        self.lock = asyncio.Lock()
        self.ids = 0
        self.tasks: set[asyncio.Task] = set()  # sends in flight (a task nobody holds may be collected)
        self.down = False  # the server is shutting down: no session starts any more

    def _emit(self, loop: asyncio.AbstractEventLoop):
        def emit(msg: dict) -> None:  # from the session thread
            if loop.is_closed():
                return  # the server has shut down: no page is left to tell
            try:
                loop.call_soon_threadsafe(self._broadcast, json.dumps(msg), msg)
            except RuntimeError:  # closed between the check and the call
                pass
        return emit

    def _spawn(self, coro) -> None:
        task = asyncio.ensure_future(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    def _broadcast(self, text: str, msg: dict) -> None:
        # a frame may be skipped, but not the one a pause parks on: no other comes until Resume
        frame, to = msg.get("type") == "frame" and not (msg.get("sim") or {}).get("paused"), msg.get("to")
        for ws, (pid, tr) in list(self.pages.items()):
            if "to" in msg and pid != to:
                continue  # an answer to another page's command
            if frame and (tr is None or tr.get_write_buffer_size() > BACKLOG):
                continue  # a page that cannot keep up (or is going) skips frames, never anything else
            self._spawn(self._send(ws, text))
        if msg.get("fatal"):  # the session is gone: the pages reconnect to a new one (and its hello)
            for ws in list(self.pages):
                self._spawn(ws.close(code=WSCloseCode.INTERNAL_ERROR, message=b"session stopped"))

    @staticmethod
    async def _send(ws: web.WebSocketResponse, text: str) -> None:
        if not ws.closed:
            try:
                await ws.send_str(text)
            except ConnectionError:
                pass  # the page left: its handler cleans up

    async def join(self, ws: web.WebSocketResponse, transport: asyncio.Transport | None) -> int:
        async with self.lock:
            await self._ready()
            self.live.gate.watch(True)
            self.ids += 1
            me = self.ids
            self.pages[ws] = (me, transport)
            still = self.live.still if self.live.gate.paused else None  # the machine as it stands (no frames until Resume)
        await ws.send_str(json.dumps({**self.live.hello(), "you": me}))
        if still is not None:
            await ws.send_str(json.dumps(still))
        return me

    async def _ready(self) -> None:
        """A live session, running (paused until a page joins); a dead one replaced."""
        loop = asyncio.get_running_loop()
        if self.live is not None and not self.live.thread.is_alive():  # died (fatal): start anew
            live, self.live = self.live, None
            await _stopped(live)
            if self.keep is not None:
                snapshot.discard(self.keep)  # what it was may be what killed it
        if self.down:
            raise RuntimeError("the server is shutting down")
        if self.live is None:
            live = await loop.run_in_executor(None, self._build, self._emit(loop))  # seconds: the server may go meanwhile
            if self.down:  # shut down while it was built: never started
                await _stopped(live)  # its certifier (no thread yet)
                raise RuntimeError("the server is shutting down")
            self.live = live
            self.live.gate.watch(False)  # built unwatched: join opens it
            self.live.start()

    def _build(self, emit) -> Live:
        """The session: as it was kept (host/snapshot.py), else cold. Ways out off its thread (host/certify.py)."""
        rig = json.loads((WEB / "assets" / "rig.json").read_text())
        report.warm(rig)  # the frames' IK kernels load here, off the session thread
        live, h = None, snapshot.head(self.keep) if self.keep is not None else None
        if h is not None:
            try:
                live = Live(rig, emit, ball=h["ball"], powered=h["on"], background=True)
                snapshot.restore(live, self.keep)
                live.keep = self.keep
                if live.gate.paused:
                    live.still = live._frame()  # what a page joining is shown
                print(f"live session restored at t {live.plant.t:.3f} s (kept {time.time() - h['saved']:.0f} s ago)",
                      flush=True)
                return live
            except Exception as e:  # noqa: BLE001 — not restorable: cold, as before
                print(f"live snapshot not restored ({type(e).__name__}: {e}): cold boot", flush=True)
                snapshot.discard(self.keep)
                if live is not None:
                    live.stop()  # its motion space's sessions (no thread yet)
        live = Live(rig, emit, background=True)
        live.keep = self.keep
        return live

    async def prewarm(self) -> None:
        """At server start: the session built before the first page asks for it."""
        async with self.lock:
            try:
                await self._ready()
            except Exception as e:  # noqa: BLE001 — the first page retries and is told why
                print(f"live session not prebuilt: {e}", flush=True)

    async def leave(self, ws: web.WebSocketResponse) -> None:
        async with self.lock:
            self.pages.pop(ws, None)
            if not self.pages and self.live is not None:
                self.live.gate.watch(False)  # kept, parked: the next page (a reload) finds it as it was

    async def shutdown(self) -> None:
        """The server's cleanup: the session stops, and none starts after it."""
        self.down = True
        await self.close()

    async def close(self) -> None:
        async with self.lock:  # after a prewarm still building
            if self.live is not None:
                live, self.live = self.live, None
                await _stopped(live)
                if self.keep is not None:  # stopped between chunks: kept, unless it had died
                    keep = (lambda: snapshot.discard(self.keep)) if live.fatal else (lambda: snapshot.keep(live, self.keep))
                    await asyncio.shield(asyncio.get_running_loop().run_in_executor(None, keep))


async def _stopped(live: Live) -> None:
    """Stop a session off the event loop, whatever happens to the waiter: a
    page's handler cancelled while it replaces a dead session (`_ready`), or
    the cleanup's, would otherwise cancel the queued stop too, and the
    session, already let go, would run on."""
    await asyncio.shield(asyncio.get_running_loop().run_in_executor(None, live.stop))


SESSION = web.AppKey("session", Session)
HOSTS = web.AppKey("hosts", frozenset)


def _not_a_number(name: str):
    raise ValueError(f"{name} is not a number")


def _local(request: web.Request) -> str | None:
    """Why a /ws request is refused, or None: only this computer's own pages
    drive the machine (Host checked too: a DNS-rebound name with this
    server's address and port is not one of them)."""
    try:
        host = urlsplit(f"//{request.host}").hostname
    except ValueError:
        return f"host {request.host!r} is not a host name"
    if host not in request.app[HOSTS]:
        return f"host {request.host} is not this computer"
    origin = request.headers.get("Origin")  # browsers always send it; local tools may not
    if origin is not None and urlsplit(origin).netloc != request.host:
        return f"origin {origin} is not this server's"
    return None


async def socket(request: web.Request) -> web.WebSocketResponse:
    session = request.app[SESSION]
    if why := _local(request):
        raise web.HTTPForbidden(text=f"/ws: {why}")
    ws = web.WebSocketResponse(heartbeat=HEARTBEAT)  # a pong is read even while join builds (aiohttp ≥ 3.10)
    await ws.prepare(request)
    try:
        try:
            me = await session.join(ws, request.transport)
        except Exception as e:  # noqa: BLE001 — the page is told why there is no session
            if not ws.closed:  # a page gone meanwhile hears nothing
                await ws.send_str(json.dumps({"type": "error", "message": f"no live session: {e}", "fatal": True}))
                await ws.close()
            return ws
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            try:
                cmd = json.loads(msg.data, parse_constant=_not_a_number)
            except ValueError as e:  # JSONDecodeError too
                await ws.send_str(json.dumps({"type": "refused", "re": None, "message": f"not JSON: {e}"}))
                continue
            if session.live is None or not session.live.thread.is_alive():
                await ws.send_str(json.dumps({"type": "error", "message": "the session stopped: reconnecting"}))
                continue
            session.live.command(cmd, me)
    finally:
        await session.leave(ws)
    return ws


async def index(_request: web.Request) -> web.FileResponse:
    return web.FileResponse(WEB / "index.html")


async def _prewarm(app: web.Application) -> None:
    app[SESSION]._spawn(app[SESSION].prewarm())


def make_app(prewarm: bool = False, bind: str | None = None, keep: Path | None = None) -> web.Application:
    """prewarm: build the live session at startup (the server's; tests build it on their first page);
    bind: the address it is served on, if not this computer's own (pages reaching it by it drive it too);
    keep: where the session is kept across restarts (the server's: host/snapshot.py PATH; tests: none)."""
    app = web.Application(middlewares=[no_cache])
    app[SESSION] = Session(keep)
    app[HOSTS] = frozenset(LOCAL | ({bind} if bind else set()))
    if prewarm:
        app.on_startup.append(_prewarm)
    app.on_cleanup.append(lambda a: a[SESSION].shutdown())
    app.router.add_get("/ws", socket)
    inspect.add_routes(app, _local)  # /api/: the pages' geometry questions (host/inspect.py)
    place.add_routes(app, _local)  # /api/place: the joints at a pose (host/place.py: the pages run no IK)
    simulate.add_routes(app, _local)  # /api/simulate: the agent page's runs (host/simulate.py)
    RUNS.mkdir(parents=True, exist_ok=True)
    app.router.add_static("/runs/", RUNS)
    app.router.add_get("/", index)
    app.router.add_get("/assets/{name:.+}", gzipped.handler(WEB / "assets"))  # large build products, gzipped
    app.router.add_static("/", WEB)
    return app


def main() -> None:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8710
    host = sys.argv[2] if len(sys.argv) > 2 else "127.0.0.1"  # felix's deploy binds its Tailscale address
    qos.interactive()  # the loop that sends the frames, ahead of batch work too
    print(f"serving {WEB} at http://{host}:{port}/ (control: /control.html, replay: /replay.html)", flush=True)
    web.run_app(make_app(prewarm=True, bind=None if host in LOCAL else host, keep=snapshot.PATH),
                host=host, port=port, print=None)


if __name__ == "__main__":
    main()
