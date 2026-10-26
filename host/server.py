"""The host's server: the pages, the live session and the recorded runs.

    uv run python -m host.server [port] [addr] [--machine sim|real:<dev>|emu]   # 8710 on 127.0.0.1; felix: its Tailscale IP
    SP2_ALLOW=100.79.106.79 …                    # who else may reach it (host/access.py; loopback always)
- web/ as static files (index.html: the agent's page; control.html: the operator's; replay.html: recorded
  runs) and hw-console's browser modules at /hwc/ (hwc.serve.mount; the pages' importmap entry "hwc/"), with
  `Cache-Control: no-cache`: the browser revalidates every file (unchanged ones come back as 304), so an
  edited ES module or a rebuilt asset is picked up on reload; large build products under /assets/ gzipped
  (host/gzipped.py: model.glb 37 → 15.8 MB);
- /ws: the live session (host/live.py), JSON both ways. It is built when
  the server starts (a cold build takes 5–20 s: the machine's falls, the
  motion space) and parks while no page is connected (a reload finds it as it was; host/gate.py, ~0 CPU), or while
  the user paused it; parked or stopped, it is written to disk and a restarted server goes on from it
  (host/snapshot.py: same code and assets only, else a cold build); every page sees the same machine (a session whose
  thread died is replaced by the next page).
  In: the session's commands; out: warming (the build's steps, to a page
  waiting for its hello that asked, /ws?progress=1: host/warming.py), hello (with `you`, this page's id), frame,
  error, and to the page that sent a command only, refused or planned
  (host/live.py routes them with `to`). One page drives at a time (host/lease.py:
  the lease's holder; Stop, Release and Pause are every page's), a message is
  at most MAX_MSG, and a page's stream targets waiting are coalesced, Stop and
  Release ahead of them (host/inbox.py); a page whose connection is backed
  up skips frames; a fatal error closes every page's socket, and the pages
  reconnect to a new session; the server going (a restart, a deploy) closes
  them too (GOING_AWAY), so the session is kept on disk within the shutdown's
  SHUTDOWN s (host/snapshot.py), not killed with it;
- /api/: the pages' geometry questions (host/inspect.py: the collision
  report, a joint turned alone, the heat field), answered by space/; the
  joints at a pose (host/place.py: the pages run no IK, they draw from
  joints); the agent page's simulated runs (host/simulate.py: a script on the plant);
- /runs/: the recorded runs (host/record.py writes design/out/runs/<name>.json
  and their list, index.json).
Every request, these and the pages' files, is let in by host/access.py first:
this computer's, a name it is reached by (not a DNS-rebound one), an Origin
of its own, and a peer on loopback or on the allow-list (SP2_ALLOW).
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

from aiohttp import WSCloseCode, WSMsgType, web
from hwc import serve as hwc_serve

from . import gzipped, inspect, machsel, place, qos, simulate, snapshot
from .access import ALLOW, LOCAL, Allow, guard
from .inbox import refusal
from .lease import Lease
from .live import Live
from .warming import Warming

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
RUNS = ROOT / "design" / "out" / "runs"
HEARTBEAT = 10.0  # s between pings to a page; one unanswered for half that drops it (gone silently: WiFi, sleep)
BACKLOG = 6144  # bytes queued to a page past which it skips frames: ~7 deflated Balance frames (docs/architecture.md)
MAX_MSG = 64 * 1024  # bytes a page's message may be (its largest, a stream target or a throw: < 1 kB)
SHUTDOWN = 5.0  # s the pages' handlers get to end once the server goes (a launchd ExitTimeOut must be longer)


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
        self.lease = Lease()  # the page that drives the machine (host/lease.py)
        # the pages waiting for their hello, told the build's steps
        self.warming = Warming(lambda ws, text: self._spawn(self._send(ws, text)))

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

    async def join(self, ws: web.WebSocketResponse, transport: asyncio.Transport | None, told: bool = False) -> int:
        """told: the page is told the build's steps while it waits (host/warming.py)."""
        if told:
            self.warming.wait(ws)
        try:
            async with self.lock:
                await self._ready()
                assert self.live is not None  # _ready
                self.live.gate.watch(True)
                self.ids += 1
                me = self.ids
                self.pages[ws] = (me, transport)
                still = self.live.still if self.live.gate.paused else None  # the machine as it stands (no frames until Resume)
        finally:
            self.warming.joined(ws)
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
            live = await loop.run_in_executor(  # seconds (host/warming.py): the server may go meanwhile
                None, self.warming.build, self.keep, self._emit(loop), loop)
            if self.down:  # shut down while it was built: never started
                await _stopped(live)  # its certifier (no thread yet)
                raise RuntimeError("the server is shutting down")
            self.live = live
            self.live.gate.watch(False)  # built unwatched: join opens it
            self.live.start()

    async def prewarm(self) -> None:
        """At server start: the session built before the first page asks for it."""
        async with self.lock:
            try:
                await self._ready()
            except Exception as e:  # the first page retries and is told why
                print(f"live session not prebuilt: {e}", flush=True)

    async def leave(self, ws: web.WebSocketResponse) -> None:
        async with self.lock:
            me, _ = self.pages.pop(ws, (None, None))
            self.lease.leave(me)
            if not self.pages and self.live is not None:
                self.live.gate.watch(False)  # kept, parked: the next page (a reload) finds it as it was

    async def going(self) -> None:
        """The server is going: no session starts any more, and every page's socket is closed
        (GOING_AWAY: it reconnects to the restarted server), so its handler ends now and the
        cleanup keeps the session within SHUTDOWN (it waited on open pages for 60 s, past
        launchd's kill: every restart was a cold boot)."""
        self.down = True
        closing = [asyncio.ensure_future(ws.close(code=WSCloseCode.GOING_AWAY, message=b"the server is restarting"))
                   for ws in [*self.pages, *self.warming.pages]]
        if closing:  # a page gone silent never answers its close: not waited on past half of SHUTDOWN
            await asyncio.wait(closing, timeout=SHUTDOWN / 2)

    async def shutdown(self) -> None:
        """The server's cleanup: the session stops, and none starts after it."""
        self.down = True
        await self.close()

    async def close(self) -> None:
        async with self.lock:  # after a prewarm still building
            if self.live is not None:
                live, self.live = self.live, None
                await _stopped(live)
                kept = self.keep
                if kept is not None:  # stopped between chunks: kept, unless it had died
                    keep = (lambda: snapshot.discard(kept)) if live.fatal else (lambda: snapshot.keep(live, kept))
                    await asyncio.shield(asyncio.get_running_loop().run_in_executor(None, keep))


async def _stopped(live: Live) -> None:
    """Stop a session off the event loop, whatever happens to the waiter: a
    page's handler cancelled while it replaces a dead session (`_ready`), or
    the cleanup's, would otherwise cancel the queued stop too, and the
    session, already let go, would run on."""
    await asyncio.shield(asyncio.get_running_loop().run_in_executor(None, live.stop))


SESSION = web.AppKey("session", Session)


def _not_a_number(name: str):
    raise ValueError(f"{name} is not a number")


async def socket(request: web.Request) -> web.WebSocketResponse:
    session = request.app[SESSION]  # who may connect: host/access.py, before this
    ws = web.WebSocketResponse(heartbeat=HEARTBEAT, max_msg_size=MAX_MSG)  # a pong is read even while join builds
    await ws.prepare(request)
    try:
        try:
            me = await session.join(ws, request.transport, told=request.query.get("progress") == "1")
        except Exception as e:  # the page is told why there is no session
            if not ws.closed:  # a page gone meanwhile hears nothing
                await ws.send_str(json.dumps({"type": "error", "message": f"no live session: {e}", "fatal": True}))
                await ws.close()
            return ws
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            try:
                cmd = json.loads(msg.data, parse_constant=_not_a_number)
            except (ValueError, RecursionError) as e:  # JSONDecodeError too; nested past the parser's depth
                await ws.send_str(json.dumps({"type": "refused", "re": None, "message": f"not JSON: {e}"}))
                continue
            if session.live is None or not session.live.thread.is_alive():
                await ws.send_str(json.dumps({"type": "error", "message": "the session stopped: reconnecting"}))
                continue
            if why := session.lease.refuses(me, cmd):  # another page drives the machine
                await ws.send_str(json.dumps(refusal(cmd, why)))
                continue
            if session.live.command(cmd, me):  # taken: only then is the lease this page's (host/lease.py)
                session.lease.take(me, cmd)
    finally:
        await session.leave(ws)
    return ws


async def index(_request: web.Request) -> web.FileResponse:
    return web.FileResponse(WEB / "index.html")


async def _prewarm(app: web.Application) -> None:
    app[SESSION]._spawn(app[SESSION].prewarm())


def make_app(prewarm: bool = False, bind: str | None = None, keep: Path | None = None,
             allow: str | None = None) -> web.Application:
    """prewarm: build the live session at startup (the server's; tests build it on their first page);
    bind: the address it is served on, if not this computer's own (pages reaching it by it drive it too);
    keep: where the session is kept across restarts (the server's: host/snapshot.py PATH; tests: none);
    allow: who else may reach it (host/access.py; default SP2_ALLOW; loopback always)."""
    app = web.Application(middlewares=[guard, no_cache])
    app[SESSION] = Session(keep)
    app[ALLOW] = Allow.parse(os.environ.get("SP2_ALLOW") if allow is None else allow, bind)
    app.on_startup.extend([_prewarm] if prewarm else [])
    app.on_shutdown.append(lambda a: a[SESSION].going())
    app.on_cleanup.append(lambda a: a[SESSION].shutdown())
    app.router.add_get("/ws", socket)
    inspect.add_routes(app)  # /api/: the pages' geometry questions (host/inspect.py)
    place.add_routes(app)  # /api/place: the joints at a pose (host/place.py: the pages run no IK)
    simulate.add_routes(app)  # /api/simulate: the agent page's runs (host/simulate.py)
    RUNS.mkdir(parents=True, exist_ok=True)
    app.router.add_static("/runs/", RUNS)
    app.router.add_get("/", index)
    hwc_serve.mount(app, "/hwc/")  # the pages' importmap "hwc/"
    app.router.add_get("/assets/{name:.+}", gzipped.handler(WEB / "assets"))  # large build products, gzipped
    app.router.add_static("/", WEB)
    return app


def main() -> None:
    Live.pick_camera(sys.argv)  # --camera sim (default) | usb:<index> | video:<file>, out of argv (vision/cli.py)
    port, host, spec = machsel.server_args(sys.argv[1:])  # felix's deploy binds its Tailscale address
    if spec.kind != "sim":  # the real link: its bring-up session, not the pages' simulator (docs/bringup.md 1.2)
        sys.exit(machsel.run_real(spec))
    qos.interactive()  # the loop that sends the frames, ahead of batch work too
    from catching import offwire
    offwire.prestart()  # Catch's planner process (catching/offtick.py), started now: the first Catch would wait seconds
    print(f"serving {WEB} at http://{host}:{port}/ (control: /control.html, replay: /replay.html)", flush=True)
    web.run_app(make_app(prewarm=True, bind=None if host in LOCAL else host, keep=snapshot.PATH),
                host=host, port=port, print=None, shutdown_timeout=SHUTDOWN)


if __name__ == "__main__":
    main()
