"""Review of #1936 (never merged): a Balance through the real hub on the emulator, its ball sent to and fro, while the daemon's streams come late or are cut on their
way to the host."""

from __future__ import annotations

import math
import os
import queue
import random
import threading
import time

import numpy as np
import pytest

from host.session import modes
from host.session.host import LAG, Hold

from tests import built
from tests.realws import run, until
from tests.test_balance_ending_emu import balancing
from tests.test_real_client import off_loop


@pytest.fixture(autouse=True)
def _here(monkeypatch, tmp_path):
    built.ball_lag_path()
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))


class Late:
    """Both streams in their order, each message no sooner than `wait()` s after it came."""

    def __init__(self, wait) -> None:
        self.q, self.wait = queue.Queue(), wait
        threading.Thread(target=self.go, daemon=True).start()

    def put(self, fn, x) -> None:
        self.q.put((time.monotonic() + self.wait(), fn, x))

    def go(self) -> None:
        while (got := self.q.get()) is not None:
            at, fn, x = got
            if (dt := at - time.monotonic()) > 0:
                time.sleep(dt)
            fn(x)


def held(rnd):
    """The reader held up for 150 ms twice a second."""
    return lambda: max(0.0, 0.15 - time.monotonic() % 0.5)


CASES = {
    "whole": {},
    "both late by 0-60 ms": {"late": lambda rnd: lambda: rnd.uniform(0, 0.06)},
    "both held 150 ms twice a second": {"late": held},
    "both held 400 ms every 2 s": {"late": lambda rnd: lambda: max(0.0, 0.4 - time.monotonic() % 2.0)},
    "tape cut": {"tape": 1.0},
    "tape cut, telemetry 10% lost": {"tape": 1.0, "telem": 0.1},
    "tape cut, telemetry 30% lost": {"tape": 1.0, "telem": 0.3},
    "tape cut, telemetry 70% lost": {"tape": 1.0, "telem": 0.7},
}


def off(said, truth, t0) -> str:
    """How far (deg, the worse of roll and pitch) the poses said were off the daemon's own ticks, and the last known tick's pose beside them."""
    if not said or not truth:
        return "-"
    ts, ps = np.array([t for t, _ in truth]), np.array([p for _, p in truth])
    said = [x for x in said if t0 < x[0] < min(ts[-1], t0 + 7.5)]
    i = np.searchsorted(ts, [x[0] for x in said], side="right") - 1
    a = np.abs(np.array([x[1][3:5] for x in said]) - ps[i][:, 3:5]).max(1)
    b = np.abs(np.array([x[3][3:5] for x in said]) - ps[i][:, 3:5]).max(1)
    age = np.array([x[0] - x[2] for x in said]) * 1e3
    return f"off rms {np.sqrt(np.mean(a**2)):.3f} max {a.max():.2f} deg (as it was: {np.sqrt(np.mean(b**2)):.3f}, {b.max():.2f}), age median {np.median(age):.1f} max {age.max():.0f} ms, n {len(said)}"


def settled(r) -> float:
    """The ball off its target, rms over the last 0.7 s of each 2.5 s."""
    late = (r[:, 0] % 2.5 > 1.8) & np.isfinite(r[:, 1])
    return float(np.sqrt(np.mean(r[late, 1] ** 2))) if late.any() else math.nan


@pytest.mark.parametrize("case", CASES)
def test_cut(case, monkeypatch):
    seed = int(os.environ.get("RC_SEED", "1"))
    how, rnd = CASES[case], random.Random(seed)

    async def go():
        async with balancing(13.0, at=[60, 0]) as (live, a, b, mode):
            s = live.session
            host, clock, tr = s.host, s.clock, live.trials.trial
            await until(lambda: host.t >= tr.t0 + 2.0, 200)
            u0, client = getattr(host, "unposed", 0), s.machine.client
            on_tape, on_telemetry = client._on_tape, client._on_telemetry
            late = Late(how["late"](rnd)) if "late" in how else None
            truth, told, read = [], [], []  # every tick the daemon ran; what the filter was told the setpoint is; what the frames were read on
            if (was := getattr(modes, "_told", None)) is not None:

                def telling(h, *t):
                    got = was(h, *t)
                    if h is host and t:
                        told.append((t[0], np.array(got), h.ticks[-1][0] if h.ticks else math.nan, h.ticks[-1][1] if h.ticks else got))
                    return got

                monkeypatch.setattr(modes, "_told", telling)
            at_was = host.pose_at

            def pose_at(t):
                if (got := at_was(t)) is not None and t < clock.now() - 1e-3:
                    pose, age = got if isinstance(got, tuple) else (got, 0.0)
                    read.append((t - LAG, np.array(pose), t - LAG + age, pose))
                return got

            host.pose_at = pose_at

            def via(fn, share):
                def got(x):
                    if fn is on_tape:
                        truth.extend((t, np.asarray(q.pose, float)) for t, q in s.machine.timed(x))
                    if rnd.random() < share:
                        return
                    late.put(fn, x) if late is not None else fn(x)

                return got

            client._on_tape, client._on_telemetry = via(on_tape, how.get("tape", 0.0)), via(on_telemetry, how.get("telem", 0.0))
            t0, rows, last, goal = clock.now(), [], -1.0, 60.0

            def look() -> bool:
                nonlocal last
                now = clock.now()
                if now - last >= 0.05:
                    last, ball = now, s.emulator.world["ball"]
                    with s.runner.lock:
                        est, un, tilt = mode.est.state(), getattr(host, "unposed", 0) - u0, float(np.hypot(*host.setpoint[3:5]))
                    if ball is None:
                        rows.append((now - t0, math.nan, math.nan, math.nan, un, tilt, True))
                    else:
                        p = np.asarray(ball["pos"][:2])
                        err = float(np.hypot(*(np.asarray(est["pos"]) - p))) if est["ok"] else math.nan
                        rows.append((now - t0, float(np.hypot(p[0] - goal, p[1])), float(np.hypot(*p)), err, un, tilt, False))
                return bool(b.trials) or now - t0 > 16.0

            for _ in range(3):  # to and fro
                goal = -goal
                await off_loop(a.command, {"type": "target", "x": goal, "y": 0.0})
                sent = clock.now()
                await until(lambda sent=sent: look() or clock.now() > sent + 2.5, 300)
            await until(look, 300)
            trial = b.trials[0] if b.trials else None
            client._on_tape, client._on_telemetry = on_tape, on_telemetry
            if late is not None:
                late.q.put(None)
            return rows, trial, isinstance(host.mode, Hold), s.runner.trips, off(told, truth, t0), off(read, truth, t0)

    try:
        rows, trial, holds, trips, told, read = run(go(), 500)
    except Exception as e:
        print("== ENDED", case, seed, type(e).__name__, str(e)[:300])
        raise
    r = np.array([x[:6] for x in rows if x[0] < 7.5], float)
    gone = next((round(x[0], 2) for x in rows if x[6]), None)
    checks = {c["name"][:12]: c["value"] for c in (trial or {}).get("checks", []) if not c["ok"]}
    print(
        f"== {case} | seed {seed} | est off rms {np.sqrt(np.nanmean(r[:, 3] ** 2)):.2f} max {np.nanmax(r[:, 3]):.1f} mm, none {np.isnan(r[:, 3]).mean():.0%}; ball farthest {np.nanmax(r[:, 2]):.0f} mm, gone {gone}; "
        f"tilt max {r[:, 5].max():.1f} rms {np.sqrt(np.mean(r[:, 5] ** 2)):.2f}, off goal in the last 0.7 s rms {settled(r):.1f} mm; told {told}; read on {read}; unposed {rows[-1][4]}; ended {(trial or {}).get('ended')} ok {(trial or {}).get('ok')} not ok: {checks}; holds {holds} trips {trips}"
    )
