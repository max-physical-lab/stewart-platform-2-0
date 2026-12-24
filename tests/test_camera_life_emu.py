"""A camd camera's life through the whole served machine (#1970): the emulator served as the hub serves it, with a RemoteSensor on a fake camd
(tests/camdfake.py) in the place of the emulator's own camera, so the trials, looks, Stops and refusals are the pages'."""

from __future__ import annotations

import json
import threading
import time
from typing import Any, cast

import numpy as np
import pytest

from control.estimator import BallKF
from host.served import realball
from host.served.realsensor import RealSensor
from host.session import automodes, modegate
from host.session.host import Hold
from host.session.modes import Balance
from tests import built
from tests.camdfake import Camd, lazy, slow
from tests.realws import emu_server, enable_on, next_msg, run, until

BROKE = "camd closed the socket"
CUT = f"the camera stopped: {BROKE}"


@pytest.fixture(autouse=True)
def _here(tmp_path, monkeypatch):
    built.ball_lag_path()
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))


class Bench:
    def __init__(self, ws, live, camd: Camd):
        self.ws, self.live, self.camd, self.told = ws, live, camd, []
        say = live._out
        live._out = lambda m: (self.told.append(m), say(m))[1]

    @property
    def s(self):
        return self.live.session

    @property
    def rs(self) -> RealSensor:
        return self.s.runner.sensor

    async def send(self, **msg) -> None:
        await self.ws.send_str(json.dumps(msg))

    async def balance(self, secs: float, **more) -> Any:
        """A Balance asked for and running: its Trial."""
        old = self.live.trials.trial
        await self.send(type="mode", mode="balance", secs=secs, **more)
        await until(lambda: self.live.trials.trial not in (None, old), 120)
        return self.live.trials.trial

    async def ended(self) -> dict:
        return await next_msg(self.ws, "trial", timeout=180)

    def log(self, *kinds: str) -> list[tuple[str, str]]:
        return [(e["kind"], e.get("why", "")) for k in kinds for e in self.s.log.events(k)]

    def why_not(self) -> list[str]:
        return [m["why"] for m in modegate.missing(modegate.snapshot(cast(Any, self.live)), "balance")]

    def held(self) -> None:
        """The plate held with power, no trial and no camera left."""
        assert isinstance(self.s.host.mode, Hold) and self.s.runner.tripped is None and self.s.status().state == "on"
        assert self.live.trials.trial is None and self.live.trials.camera is None


def bench(body, camd: Camd) -> None:
    async def go():
        async with emu_server(booted=True, camera="emu") as (c, hub, live):
            live.stage_max = "S2"
            ws = await c.ws_connect("/ws")
            me = (await next_msg(ws, "hello"))["you"]
            await ws.send_str(json.dumps({"type": "claim"}))
            await until(lambda: hub.lease.holder == me)
            await enable_on(ws, live, 60)
            await until(lambda: live.session.report()["camera"]["state"] == "live", 60)
            s = live.session
            cam = s.runner.sensor.cam
            with s.runner.lock:
                s.runner.sensor = RealSensor(lazy(camd, s.clock.now), cam, s.clock.now)
            await body(Bench(ws, live, camd))
            await ws.close()

    try:
        run(go(), 600)
    finally:
        camd.close()


def test_a_break_while_it_balances_ends_it_at_once_and_the_next_trial_runs_on_a_new_connection():
    async def body(b: Bench):
        trial = await b.balance(60, record="lost")
        await until(lambda: b.s.host.t > trial.t0 + 2.0, 60)
        out: list = []
        say = b.live._out
        b.live._out = lambda m: (out.append(m), say(m))[1]
        t0 = b.s.host.t
        b.camd.drop()
        t = await b.ended()
        assert t["ended"] == CUT and not t["ok"], t
        await until(lambda: any(m["type"] == "recorded" for m in out), 120)
        said = [(m["type"], m.get("ended", m.get("message"))) for m in out if m["type"] in ("trial", "ended", "recorded", "error")]
        assert sorted(said) == [("ended", CUT), ("error", f"holding: {CUT}"), ("recorded", CUT), ("trial", CUT)], said
        assert b.s.host.t - t0 < 3.0
        b.held()
        assert b.log("camera_fault", "watchdog_hold") == [("camera_fault", BROKE), ("watchdog_hold", CUT)]
        assert b.rs.state == "idle" and b.rs.sensor.wants == 0 and not b.why_not() and b.s.report()["mode"] == "idle"
        await b.balance(4)
        assert (await b.ended())["ended"] == "done" and b.camd.opened == 2 and b.rs.sensor.wants == 0

    bench(body, Camd())


def test_a_break_while_it_is_certified_refuses_it_with_the_reason_and_the_next_one_runs(monkeypatch):
    entered, go_on, real = threading.Event(), threading.Event(), automodes.build

    def slow_build(*a, **k):
        mode = real(*a, **k)
        entered.set()
        go_on.wait(60)
        return mode

    monkeypatch.setattr(automodes, "build", slow_build)

    async def body(b: Bench):
        await b.send(type="mode", mode="balance", secs=5)
        await until(entered.is_set, 120)
        await until(lambda: b.camd.subscribers == 1, 10)
        b.camd.drop()
        go_on.set()
        said = (await next_msg(b.ws, "refused", re="mode", timeout=60))["message"]
        assert f"camera: {BROKE}: the trial is not run" in said, said
        b.held()
        assert b.rs.state == "idle" and b.rs.sensor.wants == 0
        await b.balance(4)
        assert (await b.ended())["ended"] == "done" and b.camd.opened == 2

    bench(body, Camd())


def _ball_off_centre(monkeypatch):
    """The estimate says a ball rests 60 mm off: the plate stays tilted to the end, and while the ball is put down (tests/test_real_modes_emu.py)."""
    est = BallKF(0.4)
    est.predict(0.1, np.zeros(2))
    est.correct(0.0, np.array([60.0, 0.0]))
    off = est.state()
    monkeypatch.setattr(BallKF, "state", lambda self: off)


def test_what_a_break_while_the_ball_is_put_down_leaves(monkeypatch, capsys):
    _ball_off_centre(monkeypatch)

    async def body(b: Bench):
        trial = await b.balance(4)
        mode = cast(Balance, b.s.host.mode)
        await until(lambda: mode.ending, 60)
        assert trial.over(b.s.host.t) and not mode.levelled
        b.camd.drop()
        t = await b.ended()
        b.held()
        time.sleep(0.3)
        tilt = float(np.abs(b.s.host.setpoint - mode.base)[3:5].max())
        with capsys.disabled():
            print(f"\nput-down: ended {t['ended']!r} ok {t['ok']}, plate {tilt:.2f} deg off level, log {b.log('camera_fault', 'watchdog_hold')}")
        assert b.rs.state == "idle" and b.rs.sensor.wants == 0
        assert b.log("camera_fault") == [("camera_fault", BROKE)]
        assert t["ended"] == CUT, f"told as {t['ended']!r}, with the plate {tilt:.2f} deg off level"

    bench(body, Camd())


def test_what_a_supply_cut_while_the_ball_is_put_down_leaves(monkeypatch, capsys):
    """The other faults of the same seconds, for comparison: the machine leaves `on`."""
    _ball_off_centre(monkeypatch)

    async def body(b: Bench):
        await b.balance(4)
        mode = cast(Balance, b.s.host.mode)
        await until(lambda: mode.ending, 60)
        b.s.machine.power("stop")
        t = await b.ended()
        with capsys.disabled():
            print(f"\nput-down, the machine stopped: ended {t['ended']!r} ok {t['ok']}")

    bench(body, Camd())


def test_a_balance_over_a_balance_leaves_no_hold_on_the_camera(capsys):
    async def body(b: Bench):
        first = await b.balance(60)
        await until(lambda: b.s.host.t > first.t0 + 4.0, 60)
        hold = b.live.trials.camera
        second = await b.balance(4)
        assert second is not first
        t = await b.ended()
        time.sleep(1.0)
        more = [m for m in b.told if m["type"] == "trial"]
        with capsys.disabled():
            print(f"\nover a trial: {len(more)} verdicts of 2 trials")
            print(f"\nover a trial: ended {t['ended']!r}, the first's hold let go {hold.done}, wants {b.rs.sensor.wants}, state {b.rs.state}")
        b.camd.drop()
        await until(lambda: b.camd.subscribers == 0, 5)
        time.sleep(0.5)
        with capsys.disabled():
            print(f"after camd broke: state {b.rs.state}, refusals {b.why_not()}, look {realball.ball(b.s) if b.rs.fault else None}")
        assert b.rs.sensor.wants == 0 and b.rs.state == "idle" and not b.why_not(), (b.rs.report(), b.why_not())

    bench(body, Camd())


def test_a_slow_camera_that_never_closes_runs_its_trial_to_the_end(capsys):
    async def body(b: Bench):
        await b.balance(26)
        t = await b.ended()
        with capsys.disabled():
            print(f"\nslow: ended {t['ended']!r}, frames {b.rs.frames}, opened {b.camd.opened}")
        assert t["ended"] == "done" and b.camd.opened == 1 and b.log("camera_fault", "watchdog_hold") == []

    bench(body, Camd(slow))


@pytest.mark.parametrize("wait", [0.0, 0.004, 0.02, 0.06])
def test_a_break_and_a_stop_together_end_it_once_held(wait):
    async def body(b: Bench):
        for first in ("break", "stop"):
            trial = await b.balance(60)
            await until(lambda t=trial: b.s.host.t > t.t0 + 1.0, 60)
            n = len(b.log("watchdog_hold"))
            if first == "break":
                b.camd.drop()
                time.sleep(wait)
                await b.send(type="power", action="stop")
            else:
                await b.send(type="power", action="stop")
                time.sleep(wait)
                b.camd.drop()
            t = await b.ended()
            assert t["ended"] in (CUT, "stopped", "because the machine left `on`: stopped"), t
            await until(lambda: b.s.status().state == "stopped", 20)
            await until(lambda: b.rs.state == "idle" and b.rs.sensor.wants == 0, 10)
            assert b.live.trials.trial is None and isinstance(b.s.host.mode, Hold) and b.s.runner.tripped is None
            assert len(b.log("watchdog_hold")) - n <= 1
            await enable_on(b.ws, b.live, 60)
        await b.balance(3)
        assert (await b.ended())["ended"] == "done"

    bench(body, Camd())


def test_a_move_asked_for_as_the_camera_breaks_still_leaves_the_next_look_a_camera(capsys):
    async def body(b: Bench):
        trial = await b.balance(60)
        await until(lambda: b.s.host.t > trial.t0 + 3.0, 60)
        home = [float(x) for x in b.s.ready()[0].home]
        b.camd.drop()
        await b.send(type="move", target=[home[0], home[1], home[2] + 2.0, *home[3:]], speed=0.5)
        t = await b.ended()
        with capsys.disabled():
            print(f"\na move over it: ended {t['ended']!r}, log {b.log('camera_fault', 'watchdog_hold')}")
        await until(lambda: b.live.trials.trial is None and b.rs.state == "idle" and b.rs.sensor.wants == 0, 60)
        await until(lambda: isinstance(b.s.host.mode, Hold), 60)
        assert b.s.status().state == "on" and not b.why_not()

    bench(body, Camd())


def test_a_page_that_left_and_then_a_break_ends_it_once():
    async def body(b: Bench):
        await b.balance(60)
        out: list = []
        say = b.live._out
        b.live._out = lambda m: (out.append(m), say(m))[1]
        await b.ws.close()
        b.camd.drop()
        await until(lambda: any(m.get("type") == "trial" for m in out), 60)
        time.sleep(0.3)
        assert len([m for m in out if m.get("type") == "trial"]) == 1
        b.held()
        assert b.rs.state == "idle" and b.rs.sensor.wants == 0

    bench(body, Camd())


def test_a_reset_of_the_machine_under_a_broken_camera_lets_go(monkeypatch):
    """The session swapped out with its trial's camera broken: the old hold goes, the new session has its own camera and no trial."""

    async def body(b: Bench):
        await b.balance(60)
        old = b.rs
        with b.s.runner.lock:  # (no pass of the tick or the watchdog between the break and the reset)
            b.camd.drop()
            time.sleep(0.05)
        await b.send(type="sim", action="reset")
        s = b.s
        await until(lambda: b.live.session is not s and b.live.session.host.t > 0, 120)
        await until(lambda: b.live.trials.trial is None and b.live.trials.camera is None, 120)
        await until(lambda: old.sensor.wants == 0 and b.camd.subscribers == 0, 10)
        assert old.sensor.stopped or old.state == "idle"

    bench(body, Camd())


def test_the_watchdogs_early_end_is_never_the_next_trials(monkeypatch):
    """The watchdog decides under the runner's lock and holds after it: whatever ran in between is what the hold ends. Here the page's next Balance is
    asked for the moment the first is told ended, a hundred times faster than a person."""

    async def body(b: Bench):
        for _ in range(4):
            trial = await b.balance(60)
            await until(lambda t=trial: b.s.host.t > t.t0 + 0.5, 60)
            b.camd.drop()
            assert (await b.ended())["ended"] == CUT
        await b.balance(3)
        assert (await b.ended())["ended"] == "done"
        assert len(b.log("watchdog_hold")) == 4

    bench(body, Camd())


