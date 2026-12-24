"""The real machine's trial through the hub (the emu half): `{type: mode, mode: balance, secs, scale}` on the emulator served as
the hub serves it. Refused without secs and above the ladder's allowance; a 10 s S1 trial ends done and its evidence is in the emulator's
ladder (ladder.emu JSON, never the real one). The emulator loads the simulator (lane n = 2) and needs the fresh assets: waits for the stamp."""

import dataclasses
import json
import threading
from typing import Any, cast

import numpy as np
import pytest

from control.estimator import BallKF
from host.served import realmodes
from host.safety.ladder import Ladder
from host.session import automodes, modegate
from host.session.host import Hold
from host.session.modes import Balance
from tests import built
from tests.realws import emu_server, enable_on, next_msg, run, until


@pytest.fixture(autouse=True)
def _fresh_ball_lag():
    built.ball_lag_path()  # Balance is refused without it: every trial here would wait out its own timeout


async def _leader(c, hub):
    ws = await c.ws_connect("/ws")
    me = (await next_msg(ws, "hello"))["you"]
    await ws.send_str(json.dumps({"type": "claim"}))
    await until(lambda: hub.lease.holder == me)
    return ws


async def _enabled(c, hub, live):
    """The leader with the machine on: a trial's own limits are checked after the readiness gate (realmodes.plan: power first)."""
    ws = await _leader(c, hub)
    await enable_on(ws, live, 60)
    return ws


def test_balance_without_secs_is_refused_and_nothing_starts(tmp_path, monkeypatch):
    monkeypatch.setenv(
        "SP2_CALIBRATION", str(tmp_path / "cal.json")
    )  # the balance's readiness reads the calibration file: none of the checkout's

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            live.stage_max = "S1"
            a = await _enabled(c, hub, live)
            await a.send_str(json.dumps({"type": "mode", "mode": "balance"}))
            assert "secs" in (await next_msg(a, "refused", re="mode"))["message"]
            assert live.trials.trial is None
            await a.close()

    run(go(), 300)


def test_scale_above_the_allowance_is_refused_with_the_allowance(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            live.stage_max = "S1"
            a = await _enabled(c, hub, live)
            await a.send_str(json.dumps({"type": "mode", "mode": "balance", "secs": 10, "scale": 0.64}))
            assert "ladder allows at most 0.25" in (await next_msg(a, "refused", re="mode"))["message"]
            await a.close()

    run(go(), 300)


def test_a_10_s_s1_trial_ends_done_and_its_evidence_is_in_the_emulators_ladder(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            live.stage_max = "S1"
            a = await _enabled(c, hub, live)
            await a.send_str(json.dumps({"type": "mode", "mode": "balance", "secs": 10, "record": "t1"}))
            t = await next_msg(a, "trial", timeout=120)
            assert t["ended"] == "done" and t["stage"] == "S1"
            assert (await next_msg(a, "recorded", timeout=180))[
                "name"
            ] == "t1"  # the trial's run is written (12-12: REAL's was not, KeyError 'machine')
            entry = json.loads(realmodes.store_path("emu").read_text())["entries"][-1]
            checks = {c["name"]: c for c in entry["checks"]}
            # the loop's overrun is the box's the test runs on, not the emulated machine's (12-01: CI ran it beside the whole suite and
            # the hub's loop ran late; alone 0.25 % against 0.5 %): every other check is the trial's own and must pass
            assert all(c["ok"] for n, c in checks.items() if n != "overrun"), checks
            assert t["ok"] is entry["ok"] is checks["overrun"]["ok"], (t, checks)
            assert Ladder(realmodes.store_path("emu"), "emu").passed("S1", live.trials.sig) is entry["ok"]
            assert not realmodes.store_path("real").exists()  # the emulator never writes the real machine's ladder
            await a.close()

    run(go(), 400)


def test_a_camera_hub_with_no_evidence_starts_balance(tmp_path, monkeypatch):
    """#623: an S2 trial once asked for an S1 pass, which only a hub without a camera could run, and each re-zero voided it."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))

    async def go():
        async with emu_server(booted=True, camera="emu") as (c, hub, live):
            live.stage_max = "S2"
            a = await _enabled(c, hub, live)
            await until(lambda: live.session.report()["camera"]["state"] == "live", 60)
            refused = modegate.missing(
                modegate.snapshot(cast(Any, live)), "balance"
            )  # (RealLive is the hub's live session, as readiness reads it)
            assert not refused, refused
            await a.send_str(json.dumps({"type": "mode", "mode": "balance", "secs": 10}))
            t = await next_msg(a, "trial", timeout=120)
            assert (t["ended"], t["stage"]) == ("done", "S2"), t
            await a.close()

    run(go(), 400)


def _ball_off(monkeypatch) -> None:
    """The estimate says a ball rests 60 mm off, whatever the camera sees: the plate stays tilted to the trial's end and while the ball is put down."""
    # A real BallKF state (one frame at t=0, filter run to 0.1 s). Taken from state() itself, so a key it reports later is in the stub too.
    est = BallKF(0.4)  # (any ball: only the calls matter)
    est.predict(0.1, np.zeros(2))
    est.correct(0.0, np.array([60.0, 0.0]))
    off = est.state()
    monkeypatch.setattr(BallKF, "state", lambda self: off)


def _unplugged():
    raise OSError("camera unplugged")


def test_a_trial_that_loses_its_camera_ends_at_once_held_and_says_so(tmp_path, monkeypatch):
    """#1970: it stood in its hold, with the camera it had lost, until its own time was up."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    secs = 60

    async def go():
        async with emu_server(booted=True, camera="emu") as (c, hub, live):
            live.stage_max = "S2"
            a = await _enabled(c, hub, live)
            await until(lambda: live.session.report()["camera"]["state"] == "live", 60)
            await a.send_str(json.dumps({"type": "mode", "mode": "balance", "secs": secs}))
            await until(lambda: live.trials.trial is not None, 120)
            s, trial = live.session, live.trials.trial
            await until(lambda: s.host.t > trial.t0 + 1.0, 60)
            s.runner.sensor.sensor.update = _unplugged
            t = await next_msg(a, "trial", timeout=60)
            assert t["ended"] == "the camera stopped: OSError: camera unplugged" and not t["ok"], t
            assert s.host.t < trial.t0 + secs / 2 and live.trials.trial is None and s.report()["mode"] == "idle"
            assert isinstance(s.host.mode, Hold) and s.runner.tripped is None and s.status().state == "on"
            refused = [m["why"] for m in modegate.missing(modegate.snapshot(cast(Any, live)), "balance")]
            assert "camera is dead: OSError: camera unplugged" in refused, refused
            await a.close()

    run(go(), 400)


def test_a_camera_lost_while_the_ball_is_put_down_is_how_the_trial_ended(tmp_path, monkeypatch):
    """The trial's time was up, so it was told as done, with the plate held where the camera had left it: tilted."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    _ball_off(monkeypatch)

    async def go():
        async with emu_server(booted=True, camera="emu") as (c, hub, live):
            live.stage_max = "S2"
            a = await _enabled(c, hub, live)
            await until(lambda: live.session.report()["camera"]["state"] == "live", 60)
            await a.send_str(json.dumps({"type": "mode", "mode": "balance", "secs": 4}))
            await until(lambda: live.trials.trial is not None, 120)
            s, trial = live.session, live.trials.trial
            mode = cast(Balance, s.host.mode)
            await until(lambda: mode.ending, 60)
            s.runner.sensor.sensor.update = _unplugged
            t = await next_msg(a, "trial", timeout=60)
            assert trial.over(s.host.t) and np.abs(s.host.setpoint - mode.base)[3:5].max() > 1.0, s.host.setpoint
            assert t["ended"] == "the camera stopped: OSError: camera unplugged" and not t["ok"], t
            assert live.trials.trial is None
            await a.close()

    run(go(), 400)


def test_a_trial_in_the_dark_is_refused_saying_how_to_light_it_and_nothing_moves(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    from host.emu.emucam import EmuCam  # lazy: defers numba

    emu_frame = (
        EmuCam.frame
    )  # the emulator's camera has no picture: give its frames the mean a dark room read on the bench
    monkeypatch.setattr(EmuCam, "frame", lambda self, row: dataclasses.replace(emu_frame(self, row), det={"lum": 6.0}))

    async def go():
        async with emu_server(booted=True, camera="emu") as (c, hub, live):
            live.stage_max = "S2"
            a = await _enabled(c, hub, live)
            await until(lambda: live.session.report()["camera"]["state"] == "live", 60)
            before = live.session.host.mode
            await a.send_str(json.dumps({"type": "mode", "mode": "balance", "secs": 10}))
            said = (await next_msg(a, "refused", re="mode", timeout=120))["message"]
            assert "dark (mean 6/255)" in said and "light set" in said, said
            assert live.trials.trial is None and live.session.host.mode is before
            await a.close()

    run(go(), 400)


def test_a_stop_while_the_balance_trial_is_built_installs_no_trial(tmp_path, monkeypatch):
    """realmodes.start: the build takes seconds; a Stop that lands in it holds the machine, and the trial (its way home, clock, meter, record)
    is not installed over that Hold (the Stop count taken before the build, checked under the tick's lock: RealLive.check_stop)."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    entered, go = threading.Event(), threading.Event()
    real = automodes.build

    def slow(*a, **k):
        mode = real(*a, **k)
        entered.set()
        go.wait(60)
        return mode

    monkeypatch.setattr(automodes, "build", slow)

    async def body():
        async with emu_server(booted=True) as (c, hub, live):
            live.stage_max = "S1"
            a = await _enabled(c, hub, live)
            await a.send_str(json.dumps({"type": "mode", "mode": "balance", "secs": 10}))
            await until(entered.is_set, 120)
            await a.send_str(json.dumps({"type": "power", "action": "stop"}))
            await until(lambda: live.session.status().state != "on", 30)
            go.set()
            assert "a Stop came while it was certified" in (await next_msg(a, "refused", re="mode"))["message"]
            assert live.trials.trial is None and live.trials.meter is None and live.recs.recording is None
            assert isinstance(live.session.host.mode, Hold) and live.session.mode == "idle"
            await a.close()

    try:
        run(body(), 400)
    finally:
        go.set()


def test_a_trial_at_a_point_rests_the_ball_there_from_its_first_tick_and_one_out_of_reach_is_refused_first(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))

    async def go():
        async with emu_server(booted=True, camera="emu") as (c, hub, live):
            live.stage_max = "S2"
            a = await _enabled(c, hub, live)
            await until(lambda: live.session.report()["camera"]["state"] == "live", 60)
            before = live.session.host.mode
            await a.send_str(
                json.dumps({"type": "mode", "mode": "balance", "secs": 10, "record": "far", "at": [200, 0]})
            )
            assert "the reach is" in (await next_msg(a, "refused", re="mode"))["message"]
            assert (
                live.trials.trial is None and live.session.host.mode is before and live.session.mode == "idle"
            )  # nothing moved: no Balance was installed on the way
            await a.send_str(
                json.dumps({"type": "mode", "mode": "balance", "secs": 10, "record": "far", "at": [20, -10]})
            )  # (the name the refused one asked for is not taken)
            await until(lambda: live.trials.trial is not None, 120)
            mode = live.session.host.mode
            assert [float(v) for v in cast(Any, mode).policy.r] == [20.0, -10.0]
            assert (await next_msg(a, "trial", timeout=120))["ended"] == "done"
            await a.close()

    run(go(), 400)


def test_a_trials_end_brings_the_plate_level_before_it_holds_and_no_balance_starts_while_it_does(tmp_path, monkeypatch):
    """#947: the trial held the last commanded tilt, and the ball rolled off. A ball the estimate says is 60 mm off keeps the
    plate tilted to the end; the Hold that follows is level, with no guard trip. Another balance asked for while it goes level
    was planned from a tilted pose: refused."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    _ball_off(monkeypatch)

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            live.stage_max = "S1"
            a = await _enabled(c, hub, live)
            start = json.dumps({"type": "mode", "mode": "balance", "secs": 4})
            await a.send_str(start)
            await until(lambda: live.trials.trial is not None, 120)
            s, trial = live.session, live.trials.trial
            mode = cast(Balance, s.host.mode)
            await until(lambda: s.host.t >= trial.t0 + trial.secs - 0.2, 60)
            assert np.abs(s.host.setpoint - mode.base).max() > 1.0, s.host.setpoint  # tilted while it balances
            await until(lambda: mode.ending, 60)
            await a.send_str(start)
            assert (
                "the machine moved while it was certified"
                in (await next_msg(a, "refused", re="mode", timeout=120))["message"]
            )
            await until(lambda: isinstance(s.host.mode, Hold), 60)
            import time as _t
            log, t9 = s.machine.log, _t.time()
            print("DIAG at hold", np.round(s.host.setpoint - mode.base, 3).tolist(), "ending", mode.ending, mode.levelling, mode.levelled, "t", round(s.host.t - trial.t0, 2), "held", log.events("watchdog_hold"), "late", log.events("rt_stream_expired"))
            try:
                await until(lambda: np.abs(s.host.setpoint - mode.base).max() < 0.05, 30)
            except AssertionError:
                print("DIAG stuck", np.round(s.host.setpoint - mode.base, 3).tolist(), s.host.mode, s.runner.tripped, "held", log.events("watchdog_hold"), [e for e in log.events() if e.get("what") not in (None,)][-12:] if False else "")
                raise
            print("DIAG level after", round(_t.time() - t9, 3))
            assert s.runner.tripped is None and live.trials.trial is None and s.status().state == "on"
            await a.close()

    run(go(), 400)
