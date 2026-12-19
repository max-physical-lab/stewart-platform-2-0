"""What the real-machine session's tests share (tests/test_real_server.py, test_real_safety.py): ws helpers and the emulated server."""

from __future__ import annotations

import asyncio
import contextlib
import functools
import json
import math
import os
import threading

import aiohttp
import numpy as np
from aiohttp.test_utils import TestClient, TestServer

from host.session import machsel
from host.served import reallive, realbuild
from host.rules.opening import Opening
from host.rtclient.machine import RtMachine
from host.served.realsession import Session
from host.server import make_app
from hwc.serve.app import HUB

from tests.emufix import powered
from tests.waiting import Budget, patient

SCALE = float(os.environ.get("SP2_EMU_SCALE", "0.25"))  # link s per wall s (the emulator keeps up on a loaded computer)
STALL_TICK = 0.2  # s between next_msg's looks at the event loop


def loaded(s: float) -> float:
    """`s` wall seconds stretched by how oversubscribed this computer is now (1-minute load over its cores, at least 1): a bound on a whole test
    or on a hub's start is a hang guard, not a speed claim, and a lane full of jobs made it run out on a hub that was only slow (#359)."""
    return s * max(1.0, os.getloadavg()[0] / (os.cpu_count() or 1))


async def claimed_ws(c, hub):
    """(a websocket that holds the lease, its page id)."""
    ws = await c.ws_connect("/ws")
    me = (await next_msg(ws, "hello"))["you"]
    await ws.send_str(json.dumps({"type": "claim"}))
    await until(lambda: hub.lease.holder == me)
    return ws, me


async def next_msg(ws, kind, timeout=30.0, has=None, **want):
    """The next message of `kind` with these fields (and `has` in its message) on the socket; AssertionError after `timeout` s (aiohttp's own
    receive timeout does not end a wait for a message that never comes: a test must not hang).

    A failure also says every error and refusal the server sent while we waited (a failed save or a refused command answers with nothing
    else, #952) and the event loop's longest
    stall (the hub drops a page whose ping goes unanswered for half of its 10 s HEARTBEAT: a stall that long ends the socket, #758)."""
    loop = asyncio.get_running_loop()
    errors: list[str] = []
    beat = [loop.time(), 0.0]  # the watch's last tick, the longest gap beyond it

    async def watch():
        while True:
            await asyncio.sleep(STALL_TICK)
            now = loop.time()
            beat[:] = now, max(beat[1], now - beat[0] - STALL_TICK)

    def heard() -> str:
        stall = max(beat[1], loop.time() - beat[0] - STALL_TICK)  # (the watch may not have run since the stall)
        said = f"; errors heard: {' | '.join(errors[-3:])}" if errors else ""
        return f"{said}; the event loop's longest stall: {stall:.1f} s"

    async def read():
        reason = "no message yet"  # the server's last text message: what it said before the socket ended
        while True:
            f = await ws.receive()
            if (
                f.type != aiohttp.WSMsgType.TEXT
            ):  # a close frame's data is its code (an int): the socket ended before the message came
                raise AssertionError(
                    f"the socket closed (code {f.data}) before {kind} {want or ''}: the server's last message: {reason}{heard()}"
                )
            m = json.loads(f.data)
            if (
                m.get("type") == kind
                and all(m.get(k) == v for k, v in want.items())
                and (has is None or has in m.get("message", ""))
            ):
                return m
            if (
                m.get("type") == "error" and m.get("fatal") and kind != "error"
            ):  # the hub stops: no live session (its build failed)
                raise AssertionError(f"the server stopped before {kind}: {m.get('message')}")
            if m.get("type") in ("error", "refused"):
                errors.append(f"refused: {m.get('message')}" if m["type"] == "refused" else str(m.get("message")))
            reason = m.get("message", m.get("type"))

    watching = asyncio.ensure_future(watch())
    try:
        return await patient(read(), loaded(timeout))
    except TimeoutError:
        raise AssertionError(f"no {kind} {want or ''}{has or ''} within {loaded(timeout):g} s{heard()}") from None
    finally:
        watching.cancel()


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
                raise AssertionError(
                    f"the socket closed (code {f.data}) before the frame: the server's last message: {said}"
                )
            m = json.loads(f.data)
            if m.get("type") == "frame":
                if pred(m):
                    return m
            else:
                said = json.dumps(m)[:300]

    try:
        return await patient(read(), timeout)
    except TimeoutError:
        raise AssertionError(
            f"no frame where {getattr(pred, '__name__', pred)} within {timeout:g} s; the last other message: {said}"
        ) from None


def fresh(m: dict, since: float) -> bool:
    """Whether frame `m` was made at or after `since` (time.perf_counter() in this process: the server is in it)."""
    return m.get("w", -1.0) >= since


def run(coro, timeout=150.0):
    """A test's coroutine to its end, or a failure after `timeout` s (a hang in the server's cleanup is a failure, not a stuck lane)."""

    async def bounded():
        return await patient(coro, loaded(timeout))

    return asyncio.run(bounded())


async def until(pred, timeout=10.0):
    """Until `pred()`; AssertionError after `timeout` awake wall s (tests/waiting.py: a paused or starved process does not spend it)."""
    budget = Budget(timeout)
    while not pred():
        assert not budget.out(), "timed out"
        await asyncio.sleep(0.02)


async def enable_on(ws, live, timeout: float = 30.0) -> None:
    """Enable over the hub until the machine is on, asked again each second it is still braked: the hub brakes a booted machine it finds
    on at connect, and the G474 refuses an Enable while the platform still settles from that ('moving': enable_at_rest's, through a page)."""
    budget, asked = Budget(timeout), None
    while (st := live.session.status()).state != "on":
        state = st.state
        # a fault carries its text (#1448: "it is fault" alone could not say which guard)
        assert not budget.out(), (
            f"not on within {timeout:g} s (it is {state}{': ' + str(st.fault) if state == 'fault' else ''})"
        )
        if state in ("stopped", "off") and (asked is None or asked.out()):
            await ws.send_str(json.dumps({"type": "power", "action": "enable"}))
            asked = Budget(1.0)
        await asyncio.sleep(0.05)


STALL_S = 60.0  # awake wall s the plate may stand without coming closer to home before a Move home is called stuck


async def home_on(ws, live, timeout: float = 240.0) -> None:
    """A booted emulator rests at pose 0 and a routine starts from home (a Run plans no way there): Move to home over the hub, certified as its own command, and wait
    for the plate to land (at home, nothing driving). A hang guard, not a deadline (#570): it fails when the plate stops coming closer for STALL_S awake seconds
    (a starved or paused test process does not spend them, tests/waiting.py), or after `timeout` of them in all; a loaded computer that runs the emulator seven
    times slower than an idle one took 10 min for 80 s of work and failed a plain 240 s deadline."""
    await ws.send_str(json.dumps({"type": "move", "target": list(live.session.ready()[0].home), "speed": 1.0}))
    await landed(live, timeout)


async def landed(live, timeout: float = 240.0) -> None:
    """Until a Move home has landed (the plate at home, nothing driving): the hang guard of `home_on` (the one wait, also the client test's)."""
    from host.served import realscripts

    whole, stall, best = Budget(timeout), Budget(STALL_S), float("inf")
    first = realscripts.at_home(
        live.session
    )  # (where the plate stood when the Move was sent, so a failure says moving-slowly from not-moving)
    while realscripts.at_home(live.session) is not None or live.started_by is not None:
        status = live.session.status()
        assert status.state != "fault", f"Move home fault: {status.fault} (at the Move: {first})"
        off = realscripts.home_offset(live.session)
        if off is not None and off < best - 0.05:
            best, stall = off, Budget(STALL_S)
        why = "stopped coming closer" if stall.out() else "did not arrive" if whole.out() else None
        assert why is None, (
            f"the plate {why}: {realscripts.at_home(live.session)} (at the Move: {first}; best {best:.2f} deg, state {status.state}, "
            f"started_by {live.started_by}, load {os.getloadavg()[0]:.1f} on {os.cpu_count()} cores)"
        )
        await asyncio.sleep(0.1)


@contextlib.asynccontextmanager
async def emu_server(
    booted: bool = False,
    camera: str | None = None,
    addr: list[int] | None = None,
    scale: float = SCALE,
    dark: bool = False,
):
    """(client, hub, the RealLive once built) of the server on `--machine emu`, through its own app. `booted`: the emulated machine starts
    on at home (host/emu/emulator.py --booted): a cold one rests on its blocks, outside the motion space, where a script has no way home.
    `addr`: the drive ID of each leg (the emulator's --addr: a wiring the firmware's CONFIG does not know). `dark`: the motor supply is off at
    the start, as the bench's is (#511)."""
    app = make_app(prewarm=True, machine=machsel.parse("emu"), opening=Opening(scale))
    real = Session.open.__func__
    extra: dict = {
        "emu": {"booted": True, "seed": 3} if booted else {} if dark else powered({})
    }  # (a cold machine is fed: the bench's dark start, #511, is for the tests of the power-up)
    if addr:
        extra["emu"]["addr"] = addr
    if camera:
        extra["camera"] = camera
    Session.open = classmethod(lambda cls, *a, **k: real(cls, *a, **{**k, **extra}))  # pyright: ignore[reportAttributeAccessIssue] -- a test patch of the classmethod
    # No idle slowdown (#589) in a test's hub: a test waits on the machine holding no lease, and past 60 wall s (a slow node) every
    # link-s wait then took 20 wall s (#902). tests/test_emurate.py tests the governor itself.
    governor = realbuild.RateGovernor
    realbuild.RateGovernor = functools.partial(governor, idle_s=math.inf)
    try:
        async with _served(app, dark) as got:
            yield got
    finally:
        Session.open = classmethod(real)  # pyright: ignore[reportAttributeAccessIssue] -- the patch undone
        realbuild.RateGovernor = governor


class Pumped:
    """A test's socket read all the time by a task of its own, its messages queued for `receive`: aiohttp answers the server's pings only
    inside receive(), and the hub drops a page whose ping goes unanswered (hwc.serve.app HEARTBEAT 10 s, half of it to answer). A test
    that waits with `until` reads nothing meanwhile: its page was dropped (the lease freed, its script held, its socket closed)."""

    def __init__(self, ws):
        self.ws, self.q = ws, asyncio.Queue()
        self.task = asyncio.get_running_loop().create_task(self._pump())

    async def _pump(self):
        while True:
            m = await self.ws.receive()
            self.q.put_nowait(m)
            if m.type in (
                aiohttp.WSMsgType.CLOSE,
                aiohttp.WSMsgType.CLOSING,
                aiohttp.WSMsgType.CLOSED,
                aiohttp.WSMsgType.ERROR,
            ):
                return

    async def receive(self, timeout=None):
        return await (self.q.get() if timeout is None else asyncio.wait_for(self.q.get(), timeout))

    async def close(self, **kw):
        r = await self.ws.close(**kw)
        self.task.cancel()
        return r

    def __getattr__(self, name):  # send_str, closed, close_code, ...: the socket's own
        return getattr(self.ws, name)


def pumping(c: TestClient) -> TestClient:
    """Every page `c` opens is read all the time (Pumped), so it answers the hub's pings: a page a test leaves unread through a pause or a slow
    computer is closed by the hub (hwc.serve.app HEARTBEAT) and loses its lease (#411)."""
    connect = c.ws_connect

    async def pumped(*a, **k):
        return Pumped(await connect(*a, **k))

    c.ws_connect = pumped  # pyright: ignore[reportAttributeAccessIssue] -- a test patch of the client
    return c


@contextlib.asynccontextmanager
async def _served(app, dark: bool = False):
    async with TestClient(TestServer(app)) as c:
        pumping(c)
        hub = app[HUB]
        ws = await c.ws_connect("/ws")  # the first page waits for the build; it is the caller's `warm`
        await next_msg(ws, "hello", 120)
        await ws.close()
        assert isinstance(hub.live, reallive.RealLive)
        h = hub.live.session.host  # the emulated machine boots (walks to its first reads) while the page is up: a command before that is refused
        if not dark:  # (a dark machine has no reads until `power motor on`)
            await until(lambda: h.enc is not None and np.isfinite(h.enc.q).all(), 60)
        yield c, hub, hub.live


class SlowEnable:
    """machine.power with `slow` (Enable) waiting `secs` first, before it is written (a reply that does not come: REPLY_TIMEOUT is 0.5 s),
    or raising `boom`. `calls` is every action in the order it was called; `answered` every action whose call has come back (returned or
    raised: the machine's answer, on either runner). The wait ends early when `release` is set (a test that has its order checked lets
    it go); `exited` is set when the wait is over. `calls`, `answered` and the events are what order checks read."""

    def __init__(self, machine, secs=0.0, boom: Exception | None = None, slow: str = "enable"):
        self.m, self.secs, self.boom, self.slow, self.calls, self.entered = machine, secs, boom, slow, [], False
        self.answered: list[str] = []
        self.release, self.exited = threading.Event(), threading.Event()
        self.real = machine.power
        machine.power = self

    def __call__(self, action, *args):
        self.calls.append(action)
        if action == self.slow:
            self.entered = True
            if self.boom is not None:
                raise self.boom
            self.release.wait(self.secs)
            self.exited.set()
        try:
            return self.real(action, *args)
        finally:
            self.answered.append(action)


STOPPED = (
    "off",
    "stopped",
    "fault",
)  # the states a page's Stop is confirmed by (web/control/gate/powerstate.js STOPPED)


FRAMES_AFTER = 2  # STOPPED frames that must follow the machine's answer: a `refused` the hub says after the call is out before them


def stop_answers(machine) -> int:
    """The Stops the machine has answered so far: on the daemon its `stop` and `stop_refused` rows (RtMachine._on_stop_outcome; a
    `stop_failed` is no answer). Taken before a page sends its Stop, as the baseline `stop_answered` waits past."""
    return sum(len(machine.log.events(k)) for k in ("stop", "stop_refused")) if isinstance(machine, RtMachine) else 0


async def stop_answered(ws, machine, since: int, timeout: float = 30.0) -> None:
    """A page's Stop with the drives off, answered as its runner answers it (#1510). A stop is never refused: with the drives off its goal
    is met, and the G474's "stop: not while off" is the board's word, not the host's. The daemon answers the call and logs those words as a
    stop_refused row (parity log:stop_refused); the page confirms the Stop from a frame that shows the machine stopped
    (web/control/proto/confirm.js 'power.stop'), and a `refused` for it fails here. The Python runner still raises the board's words and the
    hub says `refused` (that raise is dropped at B1, max-physical-lab/stewart-platform-2-0#1303).

    On the daemon the proof is the machine's answer to THIS Stop, not the state: a cold machine is off before the Stop, so a frame alone
    confirms nothing. `since` is `stop_answers` before the send; only STOPPED frames read after a new answer row count, FRAMES_AFTER of
    them, and a `refused` naming stop at any point before that fails (a call that raises is refused right after it returns: the frames that
    follow come after it)."""
    if not isinstance(machine, RtMachine):
        await next_msg(ws, "refused", timeout, has="stop")
        return

    async def read():
        after = 0
        while True:
            f = await ws.receive()
            if f.type != aiohttp.WSMsgType.TEXT:
                raise AssertionError(f"the socket closed (code {f.data}) before the Stop was confirmed")
            m = json.loads(f.data)
            if m.get("type") == "refused" and "stop" in m.get("message", ""):
                raise AssertionError(f"a stop was refused: {m.get('message')}")
            stopped = m.get("type") == "frame" and ((m.get("host") or {}).get("power") or {}).get("state") in STOPPED
            if stopped and stop_answers(machine) > since:
                after += 1
                if after >= FRAMES_AFTER:
                    return

    try:
        await patient(read(), loaded(timeout))
    except TimeoutError:
        raise AssertionError(
            f"no answer to the Stop and {FRAMES_AFTER} stopped frames after it within {loaded(timeout):g} s "
            f"(answers {stop_answers(machine)}, before the send {since})"
        ) from None


def enable_at_rest(s, timeout: float = 30.0) -> None:
    """Enable once the platform has come to rest (the G474 refuses while it moves, 'moving': a stop's braking and the plant's settling take
    a moment). A booted emulator's session needs it: the host brakes a machine it finds on at connect and never resumes it (host/link/linksup.py)."""
    end = s.clock.now() + timeout
    while True:
        try:
            return s.drive_power("enable")
        except ValueError as e:
            if "moving" not in str(e) or s.clock.now() > end:
                raise
            s.clock.sleep(0.2)


def on_again(s) -> None:
    """A booted emulator's session on again (braked at connect): the brake seen in the STATUS, enable_at_rest, then on. (12-01, a loaded
    oscar: the connect's stop was answered but the next STATUS still said on, and the enable was refused "not while on".)"""
    assert s.wait(("stopped", "off"), 10.0), s.machine.status()
    enable_at_rest(s)
    assert s.wait("on", 10.0), s.machine.status()
