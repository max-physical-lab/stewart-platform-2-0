"""Probes of the zeros lens on 97fe445d8 and 6ea2b2650 (review, not for main). Each prints what it measured (PROBE lines)."""

import asyncio
import contextlib
import json
import threading
import time

import numpy as np
import pytest

from host.cal.calibrate import HOME
from host.rtclient.conn import RtError
from host.served import idlepark, realpark, recalibrate
from host.served.realmove import Go
from host.session.host import Hold
from host.session.scriptrun import ScriptRun

from tests.helpers import routine_cmd
from tests.realws import claimed_ws, emu_server, enable_on, home_on, next_msg, run, until
from tests.test_recalibrate import PAGE, World

RHO = 150.0


class Late:
    """The runner's client whose next `set_cal_zero` answers come late. `take(delay, lost)`: the daemon takes the zeros at once, the host hears after
    `delay` wall s; `lost`: as a timeout."""

    def __init__(self, client):
        self.client, self.real, self.todo, self.inflight, self.seen = client, client.rpc, [], threading.Event(), []
        client.rpc = self.rpc

    def take(self, *what):
        self.inflight.clear()
        self.todo = list(what)

    def rpc(self, cmd, params=None, timeout_s=2.0):
        if cmd != "set_cal_zero":
            return self.real(cmd, params, timeout_s=timeout_s)
        self.seen.append((time.monotonic(), params["cal"]))
        got = self.real(cmd, params, timeout_s=timeout_s)
        if self.todo:
            delay, lost = self.todo.pop(0)
            self.inflight.set()
            time.sleep(delay)
            if lost:
                raise RtError(f"IPC RPC 'set_cal_zero' (id=0) timed out after {delay:.2f} s")
        return got


def nudge(s, d=1e-3, leg=0):
    with s.runner.lock:
        cal = np.zeros(6) if s.host.cal is None else np.asarray(s.host.cal, float).copy()
        cal[leg] += d
        s.host.cal = cal


@contextlib.contextmanager
def tapped(runner):
    """Every daemon telemetry: (wall, pose, q_read)."""
    rows, was = [], runner.machine.telemetry_cb

    def tap(snap):
        rows.append((time.monotonic(), np.array(snap.pose, float), np.array(snap.q_read, float), snap.state))
        was(snap)

    runner.machine.telemetry_cb = tap
    try:
        yield rows
    finally:
        runner.machine.telemetry_cb = was


def dist(p, path):
    d = path - p
    return float((np.linalg.norm(d[:, :3], axis=1) + RHO * np.radians(np.linalg.norm(d[:, 3:], axis=1))).min())


@pytest.mark.parametrize("case", ["none", "late 0.9 s, heard", "lost"])
def test_p1_script_over_a_lost_answer(case):
    params = {"amp": [15, 15, 10, 4, 4, 4], "hz": 0.5, "secs": 8, "ramp": 1}

    async def body():
        async with emu_server(booted=True) as (c, hub, live):
            a, _ = await claimed_ws(c, hub)
            await enable_on(a, live, 30)
            await home_on(a, live)
            s = live.session
            late = Late(s.machine.client)
            with tapped(s.runner) as rows:
                await a.send_str(json.dumps({**routine_cmd("wave", params), "record": "p1-" + case.split()[0]}))
                await until(lambda: isinstance(s.host.mode, ScriptRun) and s.host.mode.elapsed(0) > 2.5, 120)
                mode = s.host.mode
                at, before = time.monotonic(), mode.elapsed(0)
                if case != "none":
                    late.take((1.0, True) if case == "lost" else (0.9, False))
                    nudge(s)
                    await until(late.inflight.is_set, 5)
                rec = await next_msg(a, "recorded", timeout=120)
            path = np.array([mode.home.end + mode.script.trajectory(t) for t in np.linspace(0, 8, 8001)])
            off = [dist(p, path) for t, p, _, _ in rows if t > at]
            print(
                "PROBE P1", case, "| script s at the loss", round(before, 2), "| ended:", rec["ended"], "| failed:", s.runner.failed,
                "| farthest of the commanded pose from the whole path, mm:", round(max(off), 2),
                "| rows", [r["why"][:60] for r in s.log.events("cal_sync_late")],
                "| expiries", s.machine.stats.get("stream_expired"), "| trips", s.runner.trips, "| tube_overflow", s.machine.stats.get("tube_overflow"),
                flush=True,
            )  # fmt: skip
            await a.close()

    run(body(), 280)


@pytest.mark.parametrize("stop_first", [True, False])
@pytest.mark.parametrize("delay", [0.0, 0.7, 1.0])
def test_p2_enable_while_an_answer_is_under_way_and_new_zeros_wait(delay, stop_first):
    async def body():
        async with emu_server(booted=True) as (c, hub, live):
            a, _ = await claimed_ws(c, hub)
            await enable_on(a, live, 30)
            await home_on(a, live)
            s = live.session
            await until(lambda: isinstance(s.host.mode, Hold), 60)
            if stop_first:
                await a.send_str(json.dumps({"type": "power", "action": "stop"}))
                await until(lambda: s.status().state == "stopped", 20)
            await a.send_str(json.dumps({"type": "power", "action": "release"}))
            await until(lambda: s.status().state == "off", 20)
            time.sleep(0.5)
            late = Late(s.machine.client)
            if delay:
                late.take((delay, delay == 1.0))  # (1.0: lost)
            nudge(s, 1e-4)
            if delay:
                await until(late.inflight.is_set, 5)
            with tapped(s.runner) as rows:
                nudge(s, np.radians(3.0), leg=1)  # what a calibration writes at rest
                t0 = time.monotonic()
                asks, whys = 0, set()
                while s.status().state != "on" and not s.runner.failed and time.monotonic() < t0 + 20:
                    if s.status().state == "off":
                        with s.runner.lock:
                            whys.add((s.runner.enable_late or "none")[:75])
                        await a.send_str(json.dumps({"type": "power", "action": "enable"}))
                        asks += 1
                    await asyncio.sleep(0.05)
                on = time.monotonic()
                told = [round(t - on, 3) for t, _ in late.seen if t >= t0]
                await until(lambda: time.monotonic() > on + 2.5, 5)
                q_on = next(q for t, _, q, st in rows if t >= on - 0.05)
                frozen, pose_held = s.host.trim_frozen, rows[-1][1]
                hold = np.degrees(rows[-1][2] - q_on)
                n = len(rows)
                up = [*map(float, HOME[:2]), float(HOME[2]) + 0.5, *map(float, HOME[3:])]
                await a.send_str(json.dumps({"type": "move", "target": up, "speed": 0.05}))
                await until(lambda: isinstance(s.host.mode, Go) or time.monotonic() > on + 12, 20)
                go = s.host.mode
                await until(lambda: isinstance(s.host.mode, Hold), 60)
                time.sleep(2.0)
                moved = np.degrees(rows[-1][2] - rows[n - 1][2])
                w, q = np.array([r[0] for r in rows]), np.degrees([r[2] for r in rows])
                k = np.searchsorted(w, w - 0.1).clip(0)  # (over 0.1 s: the daemon's telemetry comes at 50 Hz)
                speed = [float((np.abs(q[a:b] - q[k[a:b]]).max(1) / np.maximum(w[a:b] - w[k[a:b]], 0.05)).max()) for a, b in ((0, n), (n, len(w)))]
                print(
                    "PROBE P2 delay", delay, "| stop first", stop_first, "| asked", asks, sorted(whys), "| trim frozen while held:", frozen,
                    "| Move planned over mm:", round(dist(np.asarray(up), pose_held[None]), 2), "in s", round(go.plan.T, 2) if isinstance(go, Go) else None,
                    "| fastest crank deg/s held, moving:", [round(x, 1) for x in speed], "| enable to on", round(on - t0, 3), "s | zeros sent, s after on:", told,
                    "| cranks turned while held 2.5 s, deg:", hold.round(2).tolist(), "| by a 0.5 mm Move after, deg:", moved.round(2).tolist(),
                    "| moved:", (live.idle.moved or {}).get("outcome"), "| trips", s.runner.trips, "| failed", s.runner.failed, flush=True,
                )  # fmt: skip
            await a.close()

    run(body(), 280)


def test_p3_an_idle_park_refused_for_late_zeros():
    async def body():
        async with emu_server(booted=True) as (c, hub, live):
            a, _ = await claimed_ws(c, hub)
            await enable_on(a, live, 30)
            await home_on(a, live)
            await a.close()
            s, start, asked = live.session, realpark.start, []

            def late_once(*args):
                asked.append(time.monotonic())
                if len(asked) == 1:
                    s.runner._unheard["set_cal_zero"] = "IPC RPC 'set_cal_zero' (id=1) timed out after 1.00 s"
                    try:
                        start(*args)
                    finally:
                        s.runner._unheard.pop("set_cal_zero", None)
                else:
                    start(*args)

            realpark.start = late_once
            idlepark.PARK_AFTER, was = 3.0, idlepark.PARK_AFTER
            try:
                await until(lambda: asked, 60)
                t = time.monotonic()
                await until(lambda: time.monotonic() > t + 15 or s.status().state == "off", 30)
            finally:
                realpark.start, idlepark.PARK_AFTER = start, was
            print("PROBE P3 asked", len(asked), "| zeros late now:", s.runner.cal_late, "| state", s.status().state, "| pinned:", live.idle.pinned, flush=True)

    run(body(), 280)


@pytest.mark.parametrize("how", ["power stop", "stopScript", "none"])
def test_p4_a_go_over_a_lost_answer_with_a_new_calibration(how):
    async def body():
        async with emu_server(booted=True) as (c, hub, live):
            a, _ = await claimed_ws(c, hub)
            await enable_on(a, live, 30)
            await home_on(a, live)
            s = live.session
            late = Late(s.machine.client)
            up = [*map(float, HOME[:2]), float(HOME[2]) + 15.0, *map(float, HOME[3:])]
            with tapped(s.runner) as rows:
                await a.send_str(json.dumps({"type": "move", "target": up, "speed": 0.05}))
                await until(lambda: isinstance(s.host.mode, Go) and s.host.mode.t0 is not None, 60)
                go = s.host.mode
                late.take((1.0, True))
                nudge(s, np.radians(1.0), leg=1)
                await until(late.inflight.is_set, 5)
                t = time.monotonic()
                if how != "none":
                    msg = {"type": "power", "action": "stop"} if how == "power stop" else {"type": "stopScript"}
                    await a.send_str(json.dumps(msg))
                await until(lambda: s.host.mode is not go, 60)
                held = time.monotonic()
                time.sleep(2.5)
            z = [(w - t, p[2]) for w, p, _, _ in rows if w >= t]
            rest = next((w for w, h in z if abs(h - z[-1][1]) < 0.02), None)
            print(
                "PROBE P4", how, "| T", round(go.plan.T, 2), "| host hold after", round(held - t, 3), "s | commanded z at rest after", round(rest, 3),
                "s, rose", round(z[-1][1] - z[0][1], 2), "mm | state", s.status().state, "| moved", live.idle.moved and live.idle.moved.get("outcome"),
                "| failed", s.runner.failed, "| trips", s.runner.trips, "| zeros sent", len(late.seen), flush=True,
            )  # fmt: skip
            await a.close()

    run(body(), 280)


def _late_world(monkeypatch):
    monkeypatch.setattr(recalibrate, "POLL_S", 0.01)
    w = World(monkeypatch)
    w.settling, w.unsettled = 10**6, "cal_late"
    return w


def test_p5_a_recalibration_whose_zeros_are_never_confirmed(monkeypatch):
    w = _late_world(monkeypatch)
    t = time.monotonic()
    got = w.run()
    print("PROBE P5 never", got["code"], "|", got["why"], "| s", round(time.monotonic() - t, 2), "| moves", len(w.moves), "| state", w.state, flush=True)
    assert got["code"] == "no_power" and not w.moves


@pytest.mark.parametrize("how", ["stop", "cancel"])
def test_p5_a_stop_ends_the_wait(monkeypatch, how):
    w = _late_world(monkeypatch)
    monkeypatch.setattr(recalibrate, "POWER_S", 30.0)
    w.job.start(PAGE, ("me", "page"), 3)
    limit = time.monotonic() + 10
    while w.settling == 10**6:
        assert time.monotonic() < limit
        time.sleep(0.005)
    t = time.monotonic()
    if how == "stop":
        w.stopped_since = True
    else:
        w.job.cancel("power release")
    got = w.end()
    print("PROBE P5", how, got["code"], "| s", round(time.monotonic() - t, 3), "| moves", len(w.moves), "| state", w.state, flush=True)
    assert got["code"] == "stopped" and not w.moves and time.monotonic() - t < 1.0


@pytest.mark.parametrize("jitter", [0.0, 1e-3])
def test_p6_how_often_the_hosts_zeros_differ_from_the_told_ones_while_off(jitter):
    """Drives off, a backlash of 1.5 deg a leg: the share of looks at which `trim_target` is not what the daemon last confirmed, and the same for
    `host.cal` alone. `jitter`: mm on the daemon's pose, for an encoder that reads one count to and fro (the emulator's stands still)."""
    from kin.lash import LashIK, crank_ik

    async def body():
        async with emu_server(booted=True) as (c, hub, live):
            a, _ = await claimed_ws(c, hub)
            await enable_on(a, live, 30)
            await home_on(a, live)
            s = live.session
            r = s.runner
            await until(lambda: isinstance(s.host.mode, Hold), 60)
            await a.send_str(json.dumps({"type": "power", "action": "release"}))
            await until(lambda: s.status().state == "off", 20)
            late, was, n = Late(s.machine.client), r.machine.telemetry_cb, [0]

            def shaken(snap):
                n[0] += 1
                pose = list(snap.pose)
                pose[2] += jitter * (n[0] % 2)
                was(snap._replace(pose=tuple(pose)))

            r.machine.telemetry_cb = shaken
            with r.lock:
                s.host.lash = LashIK(crank_ik(s.host.ik), np.radians([1.5] * 6))
            time.sleep(1.0)
            sent, frames, told, t0, looks, differ, cal_differ = len(late.seen), n[0], None, time.monotonic(), 0, 0, 0
            cal0 = None if s.host.cal is None else np.array(s.host.cal)
            while time.monotonic() < t0 + 5.0:
                with r.lock:
                    want, told = s.host.trim_target(), r._last_cal
                    z = r._z_geom()
                    cal_differ += not np.array_equal(np.zeros(6) if s.host.cal is None else s.host.cal, np.zeros(6) if cal0 is None else cal0)
                looks += 1
                differ += told is None or tuple(float(x) for x in np.asarray(want) + z) != told
                time.sleep(0.0007)
            r.machine.telemetry_cb = was
            print(
                "PROBE P6 pose jitter mm", jitter, "| state", s.status().state, "| telemetry a second", round((n[0] - frames) / 5, 1),
                "| zeros sent a second", round((len(late.seen) - sent) / 5, 1), "| looks", looks, "| zeros not the told ones, %:", round(100 * differ / looks, 1),
                "| host.cal changed, %:", round(100 * cal_differ / looks, 1), "| failed", r.failed, flush=True,
            )  # fmt: skip
            await a.close()

    run(body(), 280)
