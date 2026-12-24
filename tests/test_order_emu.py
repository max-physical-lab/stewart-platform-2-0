"""A run handed from one mode, stop and session to the next through the real hub, daemon and camera on the emulator: at every look, under the tick's lock, the pose
history holds the ticks this session's own daemon told, each at its time, in order, none from a run or a daemon before."""

from __future__ import annotations

import threading
import time
from collections import deque

import numpy as np
import pytest

import host.served.realhold as realhold
import host.served.realsession as realsession
from control.estimator import HISTORY
from host.session import heard
from host.session.brake import Brake, stop_mode
from host.session.host import Hold
from host.session.modes import Balance

from tests import built
from tests.realws import emu_server, run, until
from tests.test_balltest_emu import on_the_plate
from tests.test_real_client import enable_when_allowed, off_loop

P = 1 / 800


@pytest.fixture(autouse=True)
def _here(monkeypatch, tmp_path):
    built.ball_lag_path()
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))


class Looks:
    """One session's history looked at every few ms on a thread of its own, and every tick its daemon told."""

    def __init__(self, session) -> None:
        self.s, self.told, self.looks, self.asks, self.end = session, [], [], [], threading.Event()
        m = session.machine
        tape, telemetry = m.on_tape_cb, m.telemetry_cb

        def on_tape(samples):
            self.told.extend((m.host_time(x.link_s), x.pose) for x in samples)
            tape(samples)

        def on_telemetry(snap):
            self.told.append((m.host_time(snap.link_s), snap.pose))
            telemetry(snap)

        m.on_tape_cb, m.telemetry_cb = on_tape, on_telemetry
        self.first = session.clock.now()
        self.thread = threading.Thread(target=self._look, daemon=True)
        self.thread.start()

    def _look(self) -> None:
        while not self.end.wait(0.004):
            with self.s.runner.lock:
                h = self.s.host
                self.looks.append((self.s.clock.now(), type(h.mode).__name__, list(h.ticks)))
                self.asks.append((self.s.clock.now(), h.mode, h.power, list(h.asked)))

    def judge(self, name: str) -> None:
        self.end.set()
        self.thread.join(5.0)
        told = sorted(((t, x) for t, x in self.told if np.isfinite(t)), key=lambda r: r[0])
        at, pose = np.array([t for t, _ in told]), np.array([x for _, x in told])
        ages, bad, modes = [], [], set()
        for now, mode, ticks in self.looks:
            modes.add(mode)
            if not ticks:
                continue
            t = np.array([t for t, _ in ticks])
            x = np.array([x for _, x in ticks])
            ages.append(now - t[-1])
            if len(t) > 1 and not np.diff(t).min() >= P / 2 - 1e-12:
                bad.append((now, mode, "order or spacing", float(np.diff(t).min())))
            if t[-1] > now + 1e-3 or (len(t) > 1 and t[1] < t[-1] - HISTORY - 1e-9):
                bad.append((now, mode, "span", float(t[-1] - now), float(t[-1] - t[0])))
            own = t >= at[0]  # (what was told before this look began is not on our list)
            i = np.clip(np.searchsorted(at, t[own]), 1, len(at) - 1)
            near = [any(abs(at[j] - s) < 1e-3 and np.array_equal(pose[j], y) for j in range(max(k - 4, 0), min(k + 4, len(at)))) for k, s, y in zip(i, t[own], x[own], strict=True)]
            if not all(near):
                bad.append((now, mode, "a pose no tick had", int(len(near) - sum(near))))
        ages = np.array(ages) * 1e3
        print(f"{name}: {len(self.looks)} looks, modes {sorted(modes)}, newest tick p50 {np.median(ages):.1f} p99 {np.percentile(ages, 99):.1f} max {ages.max():.1f} ms old, unposed {self.s.host.unposed}, bad {len(bad)}: {bad[:5]}")
        assert len(self.looks) > 200 and not bad
        self._asked(name)

    def _asked(self, name: str) -> None:
        """What was asked is in order and of the stream now on; and with ticks hidden, the pose worked out from it against the daemon's own."""
        since, was, bad, same, off = {}, None, [], set(), {"past": [], "hole": []}
        for k, ((now, mode, power, asked), (_, kind, ticks)) in enumerate(zip(self.asks, self.looks, strict=True)):
            if mode is not was:
                since[id(mode)], was = now, mode
            t = [t for t, _ in asked]
            pairs = {(a, b) for a, b in zip(t, t[1:]) if b <= a}
            same |= {a for a, b in pairs if a == b}
            if any(b < a for a, b in pairs):
                bad.append((now, kind, "goes back", min(b - a for a, b in pairs)))
            if t and t[-1] > now + 1e-3:
                bad.append((now, kind, "ahead of now", t[-1] - now))
            if t and (isinstance(mode, Hold) or power != "on") and now - since[id(mode)] > 0.1:
                bad.append((now, kind, power, "asked in a hold", len(t)))
            if t and isinstance(mode, Balance) and now - since[id(mode)] > 0.1 and t[0] < since[id(mode)] - 0.02:
                bad.append((now, kind, "asked of the stream before", since[id(mode)] - t[0]))
            if k % 5 or kind != "Balance" or len(ticks) < 100 or len(asked) < 5 or now - since[id(mode)] < 0.05:
                continue
            whole = deque(ticks)
            for i in (-13, -40, -80):  # (the last tick known; the newest is what is asked for)
                got = heard.at(deque(ticks[:i]), deque(asked), ticks[-1][0], P)
                off["past"].append((ticks[-1][0] - ticks[i - 1][0], *self._off(got, ticks[-1][1]), np.abs(ticks[i - 1][1] - ticks[-1][1])[3:].max()))
            hole = deque([*ticks[:-90], *ticks[-10:]])
            for i in (-70, -50, -30, -15):
                off["hole"].append((ticks[-10][0] - ticks[-91][0], *self._off(heard.at(hole, deque(asked), ticks[i][0], P), ticks[i][1]), 0.0))
            assert heard.at(whole, deque(asked), ticks[-1][0], P)[1] == 0.0
        for what, rows in off.items():
            if rows:
                r = np.array(rows)
                print(f"{name}: {what}, {len(r)} poses worked out over {r[:, 0].min() * 1e3:.0f}..{r[:, 0].max() * 1e3:.0f} ms: tilt off p50 {np.median(r[:, 1]):.3f} p99 {np.percentile(r[:, 1], 99):.3f} max {r[:, 1].max():.3f} deg, place max {r[:, 2].max():.3f} mm; the last tick as it was: max {r[:, 3].max():.2f} deg")
        print(f"{name}: {sum(bool(a) for *_, a in self.asks)} of {len(self.asks)} looks with something asked, times two asks share {len(same)}, bad {len(bad)}: {bad[:5]}")
        assert not bad

    @staticmethod
    def _off(got, pose) -> tuple[float, float]:
        return float(np.abs(got[0] - pose)[3:].max()), float(np.abs(got[0] - pose)[:3].max())


def test_a_machine_handed_from_run_to_run_and_to_a_new_session_keeps_its_own_ticks_in_order(monkeypatch):
    stops = []

    def stop(host, label=None):
        was, ticks = type(host.mode).__name__, list(host.ticks)[-2:]
        m = stop_mode(host, label)
        stops.append((was, type(m).__name__, ticks[1][0] - ticks[0][0] if len(ticks) == 2 else None, m.T if isinstance(m, Brake) else 0.0, float(np.abs(m.target - host.setpoint).max())))
        return m

    monkeypatch.setattr(realhold, "stop_mode", stop)
    monkeypatch.setattr(realsession, "stop_mode", stop)

    async def go():
        async with emu_server(booted=True, camera="emu") as (c, _hub, live):
            a = await on_the_plate(c, live)
            one = live.session
            looks = Looks(one)
            home = [float(x) for x in one.ready()[0].home]
            try:
                async def balance():
                    await off_loop(a.command, {"type": "mode", "mode": "balance", "secs": 60.0})
                    await until(lambda: isinstance(one.host.mode, Balance) and one.host.mode.est.x is not None, 120)
                    for x in (60.0, -60.0):
                        await off_loop(a.command, {"type": "target", "x": x, "y": 0.0})
                        t = one.clock.now()
                        await until(lambda t=t: one.clock.now() > t + 0.8, 60)

                # Balance -> Move, by the page's own switch; the Move stopped half way
                await balance()
                await off_loop(a.command, {"type": "mode", "mode": "idle"})
                await until(lambda: isinstance(one.host.mode, Hold) and live.trials.trial is None, 60)
                up = [*home[:2], home[2] + 8.0, *home[3:]]
                await off_loop(a.command, {"type": "move", "target": up, "speed": 0.2})
                await until(lambda: not isinstance(one.host.mode, Hold), 60)
                t = one.clock.now()
                await until(lambda: one.clock.now() > t + 0.2, 60)
                await off_loop(a.command, {"type": "stopScript"})
                await until(lambda: isinstance(one.host.mode, Hold), 60)
                # a Balance from there, ended by the drives' Stop while the ball rolls; Enable; a Balance again, ended by a release
                await balance()
                await off_loop(a.power, "stop")
                await until(lambda: isinstance(one.host.mode, Hold) and one.status().state != "on", 60)
                await enable_when_allowed(a)
                await balance()
                await off_loop(a.power, "release")
                await until(lambda: isinstance(one.host.mode, Hold) and one.status().state != "on", 60)
                await enable_when_allowed(a)
                await balance()
                # a new emulator, daemon and session under the running Balance
                await off_loop(a.command, {"type": "sim", "action": "reset"})
                await until(lambda: live.session is not one and not live.absent, 180)
                two = live.session
                assert two.host is not one.host and two.runner is not one.runner
                after = Looks(two)
                old = one.host.ticks[-1][0] if one.host.ticks else None
                time.sleep(0)
                await enable_when_allowed(a)
                t = two.clock.now()
                await until(lambda: two.clock.now() > t + 0.5, 60)
                with two.runner.lock:
                    assert two.host.ticks and two.host.ticks[-1][0] <= two.clock.now() + 1e-3
                print(f"old session's last tick {old}, new session's {two.host.ticks[-1][0]}")
                return looks, after
            finally:
                await off_loop(a.close)

    looks, after = run(go(), 900)
    for s in stops:
        print("stop: was {}, now {}, ticks {} s apart, T {:.4f} s, {:.4f} from the setpoint".format(*s))
    looks.judge("first session")
    after.judge("second session")
    driven = [s for s in stops if s[0] in ("Balance", "Go") and s[2] is not None]
    assert len(driven) >= 3 and all(s[2] < 0.03 for s in driven)
