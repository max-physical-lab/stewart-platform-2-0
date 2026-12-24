"""Probe (never merged): a balance at speed, cut off and begun again every way, through the hub, the daemon and the emulated board."""

import contextlib
import json
import os
import random
from typing import Any

import numpy as np
import pytest

from host.session.host import Hold
from host.session.modes import Balance
from tests import built
from tests.realws import emu_server, run, until
from tests.test_balltest_emu import on_the_plate
from tests.test_real_client import enable_when_allowed, off_loop
from tests.test_stop_rests import _Setpoints

PARTS: dict[str, list[str]] = {
    "stop": ["stop", "stop-again", "stop", "stop-again"],
    "mode": ["idle", "again", "idle-again", "again"],
    "power": ["release", "silence", "release", "silence"],
    "move": ["move", "again", "stop-again", "move"],
}


def readings(t: np.ndarray, q: np.ndarray) -> np.ndarray:
    dt = np.diff(t)[:, None]
    v = np.diff(q, axis=0) / dt
    return np.abs(2 * np.diff(v, axis=0) / (dt[1:] + dt[:-1])).max(axis=1)


@pytest.mark.parametrize("part", list(PARTS))
def test_probe(part, tmp_path, monkeypatch):
    built.ball_lag_path()
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    rnd = random.Random(int(os.environ.get("CBL_SEED", "1")))
    said: list[Any] = []
    tape = _Setpoints()

    async def go():
        async with emu_server(booted=True, camera="emu") as (c, _hub, live):
            a = await on_the_plate(c, live)
            s = live.session
            s.runner.set_recording(None, tape)
            clock = s.clock

            async def swinging() -> None:
                if s.status().state != "on":
                    await enable_when_allowed(a)
                if not isinstance(s.host.mode, Balance):
                    await off_loop(a.command, {"type": "sim", "action": "place", "xy": [50, 0]})  # (a Stop at speed rolls the ball off)
                    await off_loop(a.command, {"type": "mode", "mode": "balance", "secs": 60, "at": [80, 0]})
                await until(lambda: isinstance(s.host.mode, Balance) and s.host.mode.loop_margin() is not None and s.host.mode.ball is not None, 60)
                t0 = clock.now()
                await until(lambda: clock.now() > t0 + 0.8, 60)
                side = 1
                for _ in range(2):
                    side = -side
                    await off_loop(a.command, {"type": "target", "x": 80 * side, "y": 40 * side})
                    t1, w = clock.now(), rnd.uniform(0.02, 0.3)
                    await until(lambda t1=t1, w=w: clock.now() > t1 + w, 60)

            async def still(what: str, at: float) -> None:
                await until(lambda: isinstance(s.host.mode, Hold), 60)
                said.append((what, at, clock.now()))

            for what in PARTS[part]:
                try:
                    await swinging()
                except AssertionError:
                    print("NOT SWINGING before", what, "mode", type(s.host.mode).__name__, "state", s.status().state, "ball", getattr(s.host.mode, "ball", None), "world", s.emulator.world["ball"]["pos"], flush=True)
                    break
                at = clock.now()
                n = len(tape.t)
                if what.startswith("stop"):
                    await off_loop(a.power, "stop")
                    await still(what, at)
                elif what.startswith("idle"):
                    await off_loop(a.command, {"type": "mode", "mode": "idle"})
                    await still(what, at)
                elif what == "again":
                    with contextlib.suppress(Exception):
                        await off_loop(a.command, {"type": "mode", "mode": "balance", "secs": 60, "at": [0, 80]})
                    said.append((what, at, clock.now()))
                elif what == "move":
                    with contextlib.suppress(Exception):
                        await off_loop(a.command, {"type": "mode", "mode": "move"})
                    said.append((what, at, clock.now()))
                elif what == "release":
                    await off_loop(a.power, "release")
                    await until(lambda: set(s.status().drives) == {"off"}, 30)
                    said.append((what, at, clock.now()))
                    await enable_when_allowed(a)
                elif what == "silence":
                    keep = s.machine.client.send_pose_target
                    s.machine.client.send_pose_target = lambda pose, ttl_s: None
                    t1, w = clock.now(), rnd.uniform(0.05, 0.25)
                    await until(lambda: clock.now() > t1 + w, 60)
                    s.machine.client.send_pose_target = keep
                    said.append((what, at, clock.now()))
                if what.endswith("-again"):
                    with contextlib.suppress(Exception):
                        await off_loop(a.command, {"type": "mode", "mode": "balance", "secs": 60, "at": [0, 80]})
                t2 = clock.now()
                await until(lambda t2=t2: clock.now() > t2 + 0.5, 60)
                print("EVENT", what, "state", s.status().state, "trips", s.runner.trips, "ticks", len(tape.t) - n, "mode", type(s.host.mode).__name__, flush=True)
            snap = s.machine.stats
            print("STATS", {k: v for k, v in snap.items() if any(w in k for w in ("tube", "aim", "exp", "over", "trip"))})
            f = getattr(s.runner, "_pending_snap", None)
            print("SNAP", {k: getattr(f, k) for k in dir(f) if any(w in k for w in ("crank_", "tube_", "violat", "trips", "overrun", "expir"))})
            for ev in ("rt_tube_exit", "rt_stream_expired", "watchdog_hold", "rt_abandoned", "guard_trip"):
                print("LOG", ev, [{k: v for k, v in e.items() if k in ("why", "dist", "dist_mm", "aim_age_ms", "cause", "total")} for e in s.machine.log.events(ev)][:6])
            await off_loop(a.close)

    run(go(), 280)
    t, pose, q = tape.arrays()
    gaps = np.diff(t)
    print("TICKS", len(t), "gap ms max", round(1e3 * gaps.max(), 2), "neg", int((gaps <= 0).sum()))
    ok = gaps > 1e-6
    keep = np.r_[True, ok]
    t, pose, q = t[keep], pose[keep], q[keep]
    r = readings(t, q)
    # (where the tape misses a tick the reading is not the board's)
    whole = (np.diff(t)[1:] < 0.0035) & (np.diff(t)[:-1] < 0.0035)
    print("READ max", round(float(r[whole].max()), 0), "p99.9", round(float(np.quantile(r[whole], 0.999)), 0))
    for what, at, end in said:
        w = (t >= at) & (t <= at + 1.5)
        if w.sum() < 5:
            continue
        v = np.abs(np.diff(q[w], axis=0) / np.diff(t[w])[:, None]).max(axis=1)
        moving = np.flatnonzero(v > 0.5)
        print("CUT", json.dumps({"what": what, "v0": round(float(v[:3].max()), 1), "vmax": round(float(v.max()), 1), "last_move_ms": round(1e3 * float(t[w][moving[-1]] - at), 1) if len(moving) else 0, "host_ms": round(1e3 * (end - at), 1)}))
