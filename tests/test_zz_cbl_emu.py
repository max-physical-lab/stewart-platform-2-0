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


@pytest.mark.parametrize("part", list(PARTS))
def test_probe(part, tmp_path, monkeypatch):
    built.ball_lag_path()
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    rnd = random.Random(int(os.environ.get("CBL_SEED", "1")))
    said: list[Any] = []
    tape = _Setpoints()
    raw: list[Any] = []
    ahead: list[float] = []

    async def go():
        async with emu_server(booted=True, camera="emu") as (c, _hub, live):
            a = await on_the_plate(c, live)
            s = live.session
            s.runner.set_recording(None, tape)
            kept = s.machine.on_tape_cb

            def both(samples: list[Any]) -> None:
                raw.extend(samples)
                kept(samples)

            s.machine.on_tape_cb = both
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
            print("STATS", {k: v for k, v in snap.items() if any(w in k for w in ("tube", "aim", "exp", "over", "trip", "crank", "resync", "aband"))})
            f = getattr(s.runner, "_pending_snap", None)
            print("SNAP", {k: getattr(f, k) for k in dir(f) if any(w in k for w in ("crank_", "violat", "trips", "overrun", "engine"))})
            for ev in ("rt_tube_exit", "rt_stream_expired", "watchdog_hold", "rt_abandoned", "guard_trip"):
                print("LOG", ev, [{k: v for k, v in e.items() if k in ("why", "dist", "dist_mm", "aim_age_ms", "cause", "total")} for e in s.machine.log.events(ev)][:6])
            ahead.append(s.machine.host_time(raw[-1].link_s) - raw[-1].link_s)
            await off_loop(a.close)

    run(go(), 280)
    # what the board read: the angles sent, at the tags' own times, while it had the drives on
    raw = [x for x in raw if np.isfinite(x.link_s)]
    T, L, H = (np.array([getattr(x, k) for x in raw]) for k in ("t_s", "link_s", "board_state"))
    Q = np.degrees(np.array([x.q_cmd for x in raw], float))
    A = np.array([x.aim_age_ms for x in raw])
    on, dt = H == 3, np.diff(T)
    v = np.diff(Q, axis=0) / np.where(dt > 0, dt, np.nan)[:, None]
    two = on[1:] & on[:-1]
    r = np.abs(2 * np.diff(v, axis=0) / (dt[1:] + dt[:-1])[:, None]).max(axis=1)
    three = two[1:] & two[:-1]
    step = np.abs(np.diff(Q, axis=0)).max(axis=1)
    print("TICKS", len(T), "driven", int(on.sum()), "dt ms", round(1e3 * float(dt[two].min()), 3), round(1e3 * float(dt[two].max()), 3))
    print("READ driven max", round(float(np.nanmax(r[three])), 0), "p99.9", round(float(np.nanquantile(r[three], 0.999)), 0), "speed max", round(float(np.nanmax(np.abs(v[two]))), 1), "step max deg", round(float(step[two].max()), 3), "| at or off the edge of driven: step max deg", round(float(step[~two].max(initial=0)), 3))
    for k in np.argsort(-np.where(three, r, 0))[:4]:
        print("TOP", round(float(r[k]), 0), "at", round(float(L[k + 1]), 4), "dt", np.round(1e3 * dt[k : k + 2], 3).tolist(), "v", np.round(np.abs(v[k : k + 2]).max(axis=1), 2).tolist(), "age", np.round(A[k : k + 3], 1).tolist())
    for what, at, end in said:
        at0 = at - ahead[0]
        w = np.flatnonzero((L[1:] >= at0 - 0.02) & (L[1:] <= at0 + 0.45))
        if len(w) < 5:
            print("CUT", what, "no ticks")
            continue
        sp = np.where(two[w], np.abs(v[w]).max(axis=1), 0.0)
        gone = np.flatnonzero(~on[1:][w] & (L[1:][w] > at0))
        fast = np.flatnonzero(sp > 0.5)
        rr = [float(r[k]) for k in w if k < len(r) and three[k]]
        print("CUT", json.dumps({"what": what, "v0": round(float(sp[:16].max()), 1), "vmax_driven": round(float(sp.max()), 1), "last_move_ms": round(1e3 * float(L[1:][w][fast[-1]] - at0), 1) if len(fast) else 0, "off_ms": round(1e3 * float(L[1:][w][gone[0]] - at0), 1) if len(gone) else None, "read_max": round(max(rr), 0) if rr else None, "host_ms": round(1e3 * (end - at), 1)}))
    if out := os.environ.get("OUT"):
        np.savez_compressed(f"{out}/raw-{part}.npz", T=T, L=L, H=H, Q=Q, A=A, cuts=np.array([[a, e] for _, a, e in said]), what=np.array([w_ for w_, _, _ in said]), ahead=ahead[0])
