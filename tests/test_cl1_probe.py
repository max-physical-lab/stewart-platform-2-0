"""Review probes (branch cloud/cl1-probe, not for main): each prints and writes one JSON line per case to $OUT/probe-<name>.jsonl; no verdict here."""

import asyncio
import ctypes
import json
import os
import signal
import threading
import time
from pathlib import Path

import numpy as np
import psutil
import pytest

from host import client as hc
from host.cal.calibrate import HOME
from host.rtclient.conn import RtError
from host.served.realmove import Go
from host.session.host import Hold
from host.session.scriptrun import ScriptRun
from tests.realws import claimed_ws, emu_server, enable_on, home_on, next_msg, run, until
from tests.rtstub import sp2_daemon_binary
from tests.test_real_client import client_url, enable_when_allowed, move_home, off_loop
from tests.test_stop_rests import _go_up, _setpoints

OUT = Path(os.environ.get("OUT", "/tmp/cl1"))
RHO = None


def say(name: str, **row) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    line = json.dumps({"tag": os.environ.get("TAG", "new"), **row}, default=str)
    print(line)
    with open(OUT / f"probe-{name}.jsonl", "a") as f:
        f.write(line + "\n")


@pytest.fixture(autouse=True)
def _own(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_ROUTINES_DIR", str(tmp_path / "routines"))


def daemon_pid() -> int:
    path = str(sp2_daemon_binary())
    (pid,) = [p.pid for p in psutil.Process().children(recursive=True) if p.cmdline()[:1] == [path]]
    return pid


class Watch(threading.Thread):
    """Every 5 ms: what the hub says, each change with its wall time."""

    def __init__(self, live):
        super().__init__(daemon=True)
        self.live, self.s, self.t0, self.done = live, live.session, time.monotonic(), threading.Event()
        self.seen: dict = {}
        self.rows: list = []
        self.z: list = []

    def at(self, k, v) -> None:
        if self.seen.get(k, "-") != v:
            self.seen[k] = v
            self.rows.append((round(time.monotonic() - self.t0, 3), k, v))

    def run(self) -> None:
        while not self.done.wait(0.005):
            s = self.s
            try:
                self.at("late_rows", len(s.log.events("cal_sync_late")))
                self.at("hold_rows", len(s.log.events("hold_unanswered")))
                self.at("host_died", [e.get("why") for e in s.log.events("host_died")])
                self.at("failed", str(s.runner.failed)[:120] if s.runner.failed else None)
                self.at("fatal", self.live.fatal)
                self.at("lost", s.machine.lost)
                self.at("state", s.status().state)
                self.at("fault", str(s.status().fault)[:160])
                self.at("mode", type(s.host.mode).__name__)
                self.at("moved", (self.live.idle.moved or {}).get("outcome") if self.live.idle.moved else None)
                self.at("pinned", self.live.idle.pinned)
                with s.runner.lock:
                    self.z.append((time.monotonic() - self.t0, float(s.host.setpoint[2]), float(s.host.measured()[2])))
            except Exception as e:  # noqa: BLE001 a probe
                self.at("watch_error", f"{type(e).__name__}: {e}"[:160])

    def end(self) -> list:
        self.done.set()
        self.join()
        return self.rows


def pause(pid: int, s: float) -> tuple[float, float]:
    os.kill(pid, signal.SIGSTOP)
    a = time.monotonic()
    time.sleep(s)
    os.kill(pid, signal.SIGCONT)
    return a, time.monotonic()


def span(w: Watch, t0: float, t1: float, i: int) -> float:
    z = [r[i] for r in w.z if t0 <= r[0] + w.t0 <= t1]
    return round(max(z) - min(z), 4) if z else -1.0


# 1. The daemon paused in the middle of a move, or at rest
@pytest.mark.parametrize("how_long", [0.2, 0.9, 1.3, 1.9, 2.5, 5.0])
@pytest.mark.parametrize("when", ["go", "rest", "rest-zero"])
def test_pause(when, how_long):
    async def body():
        async with emu_server(booted=True) as (c, hub, live):
            a, _ = await claimed_ws(c, hub)
            await enable_on(a, live, 30)
            if when == "go":
                go = await _go_up(a, live)
                await asyncio.sleep(0.3)
            else:
                go = None
                await home_on(a, live)
                await until(lambda: isinstance(live.session.host.mode, Hold), 60)
                await asyncio.sleep(0.5)
            pid = daemon_pid()
            w = Watch(live)
            w.start()
            await asyncio.sleep(0.05)
            if when == "rest-zero":
                with live.session.runner.lock:
                    live.session.host.cal = np.full(6, 1e-3) + np.asarray(live.session.host.cal if live.session.host.cal is not None else np.zeros(6), float)
            t0, t1 = await asyncio.to_thread(pause, pid, how_long)
            await asyncio.sleep(6.0)
            rows = w.end()
            say(
                "pause", when=when, pause_s=how_long, stopped_at=round(t0 - w.t0, 3), cont_at=round(t1 - w.t0, 3), rows=rows,
                setpoint_moves_first_s=span(w, t1, t1 + 1, 1), setpoint_moves_1_to_6s=span(w, t1 + 1, t1 + 6, 1),
                plate_moves_first_s=span(w, t1, t1 + 1, 2), plate_moves_1_to_6s=span(w, t1 + 1, t1 + 6, 2),
                go_T=None if go is None else go.plan.T,
            )
            await a.close()

    run(body(), 200)


# 2. A move let in just before the daemon went still: does it start by itself afterwards?
@pytest.mark.parametrize("how_long", [0.5, 1.3, 1.8])
@pytest.mark.parametrize("zero", [True, False])
def test_go_waiting(how_long, zero):
    async def body():
        async with emu_server(booted=True) as (c, hub, live):
            a, _ = await claimed_ws(c, hub)
            await enable_on(a, live, 30)
            await home_on(a, live)
            await next_msg(a, "planned", timeout=90)
            await until(lambda: isinstance(live.session.host.mode, Hold), 60)
            await asyncio.sleep(0.5)
            s, pid = live.session, daemon_pid()
            real, fired = s.runner._sync_cal_if_changed, []

            def hooked():
                m = s.host.mode
                if isinstance(m, Go) and m.t0 is None and not fired:
                    fired.append(time.monotonic())
                    os.kill(pid, signal.SIGSTOP)
                    threading.Timer(how_long, lambda: os.kill(pid, signal.SIGCONT)).start()
                    if zero:
                        with s.runner.lock:
                            s.host.cal = np.full(6, 1e-3) + np.asarray(s.host.cal if s.host.cal is not None else np.zeros(6), float)
                real()

            s.runner._sync_cal_if_changed = hooked
            w = Watch(live)
            w.start()
            up = [*map(float, HOME[:2]), float(HOME[2]) + 12.0, *map(float, HOME[3:])]
            await a.send_str(json.dumps({"type": "move", "target": up, "speed": 0.05}))
            await until(lambda: fired, 60)
            await asyncio.sleep(how_long + 7.0)
            rows = w.end()
            z0 = [r for r in w.z if r[0] + w.t0 <= fired[0]][-1][1]
            began = next((round(r[0] + w.t0 - fired[0], 3) for r in w.z if r[0] + w.t0 > fired[0] and abs(r[1] - z0) > 0.05), None)
            say("gowait", pause_s=how_long, zero=zero, fired_at=round(fired[0] - w.t0, 3), setpoint_leaves_after_s=began, rows=rows)
            await a.close()

    run(body(), 200)


class Lossy:
    """The client's rpc whose answers to `set_cal_zero` `lose(k)` says are lost: the daemon takes each one, the host hears nothing for its 1 s."""

    def __init__(self, client, lose):
        self.real, self.lose, self.k, self.lost, self.sent = client.rpc, lose, 0, [], 0
        client.rpc = self

    def __call__(self, cmd, params=None, timeout_s=2.0):
        if cmd == "set_cal_zero":
            self.sent += 1
            t = time.monotonic()
            if self.lose(self):
                self.real(cmd, params, timeout_s=timeout_s)
                self.lost.append(t)
                time.sleep(max(0.0, timeout_s - (time.monotonic() - t)))
                raise RtError(f"IPC RPC 'set_cal_zero' timed out after {timeout_s:.2f} s (planted)")
        return self.real(cmd, params, timeout_s=timeout_s)


def path_off(poses, table, rho) -> np.ndarray:
    """mm of the certified ball's measure from each pose to the nearest pose of the table."""
    out = []
    for p in poses:
        d = table - p
        out.append((np.linalg.norm(d[:, :3], axis=1) + rho * np.radians(np.linalg.norm(d[:, 3:], axis=1))).min())
    return np.array(out)


CORNER = {
    "points": [
        {"x": 12.0, "move": 1.0, "dwell": 0.0},
        {"x": 12.0, "y": 12.0, "move": 1.0, "dwell": 0.0},
        {"x": -12.0, "y": 12.0, "move": 1.5, "dwell": 0.0},
        {"x": -12.0, "y": -12.0, "move": 1.5, "dwell": 0.0},
        {"move": 1.0, "dwell": 1.0},
    ]
}


# 3. A running routine and one late answer (the daemon is well), or the whole host still for a while (its threads all wait: the GIL is held)
@pytest.mark.parametrize("fault", ["none", "one-late", "every-other", "host-still"])
def test_stream(fault):
    async def body():
        async with emu_server(booted=True) as (c, _hub, live):
            cl = await off_loop(hc.Client, client_url(c))
            try:
                cl.hello()
                await off_loop(cl.claim)
                done = await off_loop(lambda: cl.ask({"type": "routines", "action": "compile", "gen": "waypoints", "params": CORNER, "req": 1}, 120.0))
                await off_loop(lambda: cl.ask({"type": "routines", "action": "save", "name": "corner", "compiled": done["id"]}))
                await enable_when_allowed(cl)
                await move_home(cl, live)
                s = live.session
                home = np.asarray(s.ready()[0].home, float)
                armed = threading.Event()
                last = [False]

                def lose(l):
                    if not armed.is_set():
                        return False
                    if fault == "one-late":
                        return not l.lost
                    if fault == "every-other":
                        last[0] = not last[0]
                        return last[0]
                    return False

                lossy = Lossy(s.machine.client, lose)
                w = Watch(live)
                w.start()
                with _setpoints(s.runner) as tape:
                    await off_loop(
                        lambda: cl.command(
                            {"type": "script", "name": "routine", "routine": "corner", "record": "corner-a"},
                            until=lambda: isinstance(s.host.mode, ScriptRun), timeout=30.0,
                        )
                    )
                    mode = s.host.mode
                    await until(lambda: mode.elapsed(s.clock.now()) > 0.6, 60)
                    armed.set()
                    if fault == "host-still":
                        ctypes.PyDLL(None).usleep(ctypes.c_uint(900_000))
                        ctypes.PyDLL(None).usleep(ctypes.c_uint(400_000))
                    t = time.monotonic()
                    while time.monotonic() - t < 25 and s.host.mode is mode and not live.fatal:
                        await asyncio.sleep(0.05)
                    await asyncio.sleep(1.0)
                rows = w.end()
                ts, pose, _q = tape.arrays()
                rho = mode.followed.rho
                table = np.array([home + mode.script.trajectory(float(x)) for x in np.arange(0, mode.script.duration, 0.002)])
                on = ts >= mode.t0 + mode.home.T
                off = path_off(pose[on], table, rho)
                last_set = np.concatenate(([0.0], np.linalg.norm(np.diff(pose[on][:, :3], axis=0), axis=1) / np.maximum(np.diff(ts[on]), 1e-4)))
                say(
                    "stream", fault=fault, certified_ball_mm=mode.followed.e, worst_off_path_mm=round(float(off.max()), 3), ticks=int(on.sum()),
                    fastest_mm_s=round(float(np.percentile(last_set, 99.5)), 1), outcome=mode.outcome(), over=mode.over(s.clock.now()),
                    lost_answers=len(lossy.lost), zeros_sent=lossy.sent, recorded=[r.get("ended") for r in cl.recorded], rows=rows,
                )
            finally:
                await off_loop(cl.close)

    run(body(), 300)


# 4. Every second answer late for as long as a long move lasts: what ends it, what says it
def test_every_other():
    async def body():
        async with emu_server(booted=True) as (c, hub, live):
            a, _ = await claimed_ws(c, hub)
            await enable_on(a, live, 30)
            await home_on(a, live)
            await next_msg(a, "planned", timeout=90)
            await until(lambda: isinstance(live.session.host.mode, Hold), 60)
            await asyncio.sleep(0.5)
            s, last = live.session, [False]

            def lose(_l):
                last[0] = not last[0]
                return last[0]

            up = [*map(float, HOME[:2]), float(HOME[2]) + 14.0, *map(float, HOME[3:])]
            await a.send_str(json.dumps({"type": "move", "target": up, "speed": 0.01}))
            await next_msg(a, "planned", timeout=90)
            go = s.host.mode
            assert isinstance(go, Go)
            await until(lambda: go.t0 is not None, 60)
            lossy = Lossy(s.machine.client, lose)
            w = Watch(live)
            w.start()
            gaps, last_t, t = [], s.host.t, time.monotonic()
            f = None
            while time.monotonic() - t < 25 and not live.fatal:
                await asyncio.sleep(0.01)
                if s.host.t != last_t:
                    last_t, now = s.host.t, time.monotonic()
                    gaps.append(now)
            f = await next_msg(a, "frame", timeout=10)
            d = np.diff(gaps)
            rows = w.end()
            say(
                "everyother", go_T=go.plan.T, secs=25, lost=len(lossy.lost), sent=lossy.sent, fatal=live.fatal, failed=s.runner.failed,
                host_mirror_worst_gap_s=round(float(d.max()), 3), host_mirror_stale_share=round(float(d[d > 0.2].sum() / d.sum()), 2),
                frame_words=[k for k in f if "late" in json.dumps(f[k]) or "zero" in json.dumps(f[k])], power_can=f.get("power_can"), rows=rows[:12], n_rows=len(rows),
            )
            await a.close()

    run(body(), 200)


# 5. A Stop pressed just after a zero went unanswered
@pytest.mark.parametrize("stop", ["stopScript", "stop"])
@pytest.mark.parametrize("late", [False, True])
def test_stop_latency(stop, late):
    async def body():
        async with emu_server(booted=True) as (c, hub, live):
            a, _ = await claimed_ws(c, hub)
            await enable_on(a, live, 30)
            await _go_up(a, live)
            s = live.session
            lossy = Lossy(s.machine.client, lambda l: late and not l.lost)
            with _setpoints(s.runner) as tape:
                await asyncio.sleep(0.3) if not late else await until(lambda: lossy.lost, 20)
                await asyncio.sleep(0.1)
                pressed = time.monotonic()
                await a.send_str(json.dumps({"type": "stopScript"} if stop == "stopScript" else {"type": "power", "action": "stop"}))
                z, still = None, None
                while time.monotonic() - pressed < 6:
                    await asyncio.sleep(0.005)
                    snap = s.machine._snap()
                    now = None if snap is None else tuple(snap.pose)
                    if now != z:
                        z, still = now, time.monotonic()
                say("stoplat", stop=stop, late=late, rest_after_s=round(still - pressed, 3), state=s.status().state, mode=type(s.host.mode).__name__, failed=s.runner.failed, lost=len(lossy.lost), ticks=len(tape.t))
            await a.close()

    run(body(), 200)


# 6. The idle park comes due in the moment the zeros are not confirmed
def test_idle_park_pinned():
    async def body():
        async with emu_server(booted=True) as (c, hub, live):
            a, _ = await claimed_ws(c, hub)
            await enable_on(a, live, 30)
            await home_on(a, live)
            await until(lambda: isinstance(live.session.host.mode, Hold) and live.started_by is None, 60)
            await asyncio.sleep(0.5)
            s = live.session
            Lossy(s.machine.client, lambda l: not l.lost)
            with s.runner.lock:
                s.host.cal = np.full(6, 1e-3) + np.asarray(s.host.cal if s.host.cal is not None else np.zeros(6), float)
            await until(lambda: s.runner.cal_late is not None, 5)
            # (one round later the daemon has them: keep the state up for the park's own check, as a daemon that is late 1.2 s does)
            why = s.runner.cal_late
            live.idle._park(live.stops.epoch)
            await asyncio.sleep(1.5)
            say("idlepark", cal_late=why, cal_late_after=s.runner.cal_late, pinned=live.idle.pinned, refused=[e.get("why") for e in s.log.events("park_refused")])
            await a.close()

    run(body(), 200)


# 7. A dark open: what the page is told, and the way to a machine that moves
def test_dark_open():
    async def body():
        t = time.monotonic()
        async with emu_server(dark=True) as (c, hub, live):
            up = time.monotonic() - t
            s = live.session
            waiting = None if s.waiting is None else (s.waiting.legs, s.waiting.why)
            a, _ = await claimed_ws(c, hub)
            f = await next_msg(a, "frame", timeout=10)
            said = {k: f.get(k) for k in ("power_can", "ready", "waiting", "state", "driver")}
            said["host_power"] = (f.get("host") or {}).get("power")
            refusals = []
            for m in ({"type": "power", "action": "enable"}, {"type": "move", "target": [float(x) for x in HOME], "speed": 0.5}):
                await a.send_str(json.dumps(m))
                try:
                    refusals.append((await next_msg(a, "refused", timeout=5)).get("message"))
                except AssertionError as e:
                    refusals.append(str(e)[:200])
            t1 = time.monotonic()
            await until(lambda: live.session.waiting is None, 90)
            ready_after = time.monotonic() - t1
            await enable_on(a, live, 60)
            say("dark", hub_up_s=round(up, 1), waiting=waiting, said=said, refusals=refusals, ready_after_s=round(ready_after, 1), state=live.session.status().state, keeper=str(getattr(live.session, "keeper", None))[:80])
            await a.close()

    run(body(), 250)


# 8. The dark rule beside main's at-rest rule (#1924, #1968): one poll of `await_ready` per 10 ms, the reads as the host mirrors them
class _Open:
    """`await_ready` on scripted reads: `st(t)` and `enc(t)` give (t_read, q, qd) by link time, `supply(t)` the board's word."""

    def __init__(self, st, enc, supply):
        from types import SimpleNamespace

        from host.base.linkvocab import Status
        from host.session.host import Reading
        from host.session.ready import NotReady, await_ready
        from tests.livestub import host_stub, resting_machine, session_stub

        now = [0.0]
        host = host_stub(enc=Reading(*enc(0.0)))

        def sleep(dt):
            now[0] += dt
            host.enc = Reading(*enc(now[0]))

        machine = resting_machine(status=lambda: Status(st(now[0])[1], st(now[0])[0], state="off"), motor_supply=lambda: supply(now[0]), lost=None)
        s = session_stub(host=host, machine=machine, clock=SimpleNamespace(now=lambda: now[0], sleep=sleep))
        try:
            await_ready(s, 15.0)
            self.end, self.legs = "ready", None
        except NotReady as e:
            self.end, self.legs = str(e), e.legs
        self.t = round(now[0], 3)


NAN, Z, FAST, FIRST = np.full(6, np.nan), np.zeros(6), np.full(6, 3.0), np.full(6, np.nan)


@pytest.mark.parametrize(
    "name",
    ["dark-never-read", "dark-old-fast-rates", "dark-mirror-one-round-late", "fed-past-switch-first-read", "fed-past-switch-moving", "fed-past-switch-late-drives", "live-first-read", "live-unread-unknown-supply", "dark-one-reads-once"],
)
def test_ready_meets_rest(name):
    r = lambda t, q, qd: (t.copy(), q.copy(), qd.copy())  # noqa: E731
    off, on = (lambda t: "off"), (lambda t: "on")
    one = np.where(np.arange(6) == 2, 0.0, np.nan)
    st, enc, supply, want = {
        "dark-never-read": (lambda t: r(NAN, NAN, NAN), lambda t: r(NAN, NAN, FIRST), off, lambda o: o.t == 0.0 and "supply is off" in o.end and len(o.legs) == 6),
        "dark-old-fast-rates": (lambda t: r(NAN, NAN, NAN), lambda t: r(NAN, NAN, FAST), off, lambda o: o.t == 0.0 and "supply is off" in o.end),
        "dark-mirror-one-round-late": (lambda t: r(NAN, NAN, NAN), lambda t: r(Z, Z, FAST) if t < 0.005 else r(NAN, NAN, FAST), off, lambda o: 0 < o.t <= 0.02 and "supply is off" in o.end),
        "fed-past-switch-first-read": (lambda t: r(Z, Z, Z), lambda t: r(Z, Z, FIRST if t < 0.3 else Z), off, lambda o: o.end == "ready" and 0.29 < o.t < 0.32),
        "fed-past-switch-moving": (lambda t: r(Z, Z, Z), lambda t: r(Z, Z, FAST if t < 2.0 else Z), off, lambda o: o.end == "ready" and 1.99 < o.t < 2.02),
        "fed-past-switch-late-drives": (lambda t: r(NAN, NAN, NAN) if t < 0.5 else r(Z, Z, Z), lambda t: r(NAN, NAN, FIRST) if t < 0.5 else r(Z, Z, Z), off, lambda o: o.t == 0.0 and len(o.legs) == 6),
        "live-first-read": (lambda t: r(Z, Z, Z), lambda t: r(Z, Z, FIRST if t < 0.1 else Z), on, lambda o: o.end == "ready" and 0.09 < o.t < 0.12),
        "live-unread-unknown-supply": (lambda t: r(NAN, NAN, NAN) if t < 3 else r(Z, Z, Z), lambda t: r(NAN, NAN, FIRST) if t < 3 else r(Z, Z, Z), lambda t: None if t < 1 else "on", lambda o: o.end == "ready" and 2.99 < o.t < 3.02),
        "dark-one-reads-once": (lambda t: r(one, one, one), lambda t: r(one, one, FIRST), off, lambda o: o.t >= 15.0 and len(o.legs) == 5),
    }[name]
    o = _Open(st, enc, supply)
    say("ready", name=name, waited=o.t, end=o.end, legs=o.legs, as_expected=bool(want(o)))
    assert want(o), (o.t, o.end, o.legs)
