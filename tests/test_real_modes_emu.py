"""The real machine's trial through the hub (the emu half): `{type: mode, mode: balance, secs, scale}` on the emulator served as
the hub serves it. Refused without secs; a 10 s trial ends done. The emulator loads the simulator
(lane n = 2) and needs the fresh assets: waits for the stamp."""

import dataclasses
import json
import threading
from typing import Any, cast

import numpy as np
import pytest

from control.estimator import BallKF
from host.served import realmodes
from host.session import automodes, modegate
from hwc.serve.machine.modes import Hold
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
    """The leader with the machine on and its camera live: a trial's own limits are checked after the readiness gate (realmodes.plan: power first)."""
    ws = await _leader(c, hub)
    await enable_on(ws, live, 60)
    await until(lambda: live.session.report()["camera"]["state"] == "live", 60)
    return ws


def test_balance_without_secs_is_refused_and_nothing_starts(tmp_path, monkeypatch):
    monkeypatch.setenv(
        "SP2_CALIBRATION", str(tmp_path / "cal.json")
    )  # the balance's readiness reads the calibration file: none of the checkout's

    async def go():
        async with emu_server(booted=True, camera="emu") as (c, hub, live):
            a = await _enabled(c, hub, live)
            await a.send_str(json.dumps({"type": "mode", "mode": "balance"}))
            assert "secs" in (await next_msg(a, "refused", re="mode"))["message"]
            assert live.trials.trial is None
            await a.close()

    run(go(), 300)


def test_a_10_s_trial_ends_done_with_its_verdict_and_its_run_is_written(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))

    async def go():
        async with emu_server(booted=True, camera="emu") as (c, hub, live):
            a = await _enabled(c, hub, live)
            refused = modegate.missing(
                modegate.snapshot(cast(Any, live)), "balance"
            )  # (RealLive is the hub's live session, as readiness reads it)
            assert not refused, refused
            await a.send_str(json.dumps({"type": "mode", "mode": "balance", "secs": 10, "record": "t1"}))
            t = await next_msg(a, "trial", timeout=120)
            assert t["ended"] == "done", t
            assert (await next_msg(a, "recorded", timeout=180))[
                "name"
            ] == "t1"  # the trial's run is written (12-12: REAL's was not, KeyError 'machine')
            checks = {c["name"]: c["ok"] for c in t["checks"]}
            assert t["ok"] is all(checks.values()) is False, checks  # (no ball was put on the plate)
            # the loop's overrun is the box's the test runs on, not the emulated machine's
            assert all(checks[n] for n in ("ended", "secs", "lost")) and not checks["seen after first sight"], checks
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
            a = await _enabled(c, hub, live)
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
    """The trial's time was up and the ball was being put down when the camera stopped: the plate is levelled
    first, and the trial is told as ended by the camera, not as done."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    _ball_off(monkeypatch)

    async def go():
        async with emu_server(booted=True, camera="emu") as (c, hub, live):
            a = await _enabled(c, hub, live)
            await a.send_str(json.dumps({"type": "mode", "mode": "balance", "secs": 4}))
            await until(lambda: live.trials.trial is not None, 120)
            s, trial = live.session, live.trials.trial
            mode = cast(Balance, s.host.mode)
            await until(lambda: mode.ending, 60)
            assert np.abs(s.host.setpoint - mode.base)[3:5].max() > 1.0
            s.runner.sensor.sensor.update = _unplugged
            t = await next_msg(a, "trial", timeout=60)
            assert trial.over(s.host.t) and np.abs(s.host.setpoint - mode.base)[3:5].max() < 0.1, s.host.setpoint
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
    monkeypatch.setattr(
        EmuCam, "frame", lambda self, row: dataclasses.replace(emu_frame(self, row), px=None, det={"lum": 6.0})
    )

    async def go():
        async with emu_server(booted=True, camera="emu") as (c, hub, live):
            a = await _enabled(c, hub, live)
            before = live.session.host.mode
            await a.send_str(json.dumps({"type": "mode", "mode": "balance", "secs": 10}))
            said = (await next_msg(a, "refused", re="mode", timeout=120))["message"]
            assert "dark (mean 6/255)" in said and "light set" in said, said
            assert live.trials.trial is None and live.session.host.mode is before
            await a.close()

    run(go(), 400)


def test_a_stop_while_the_balance_trial_is_built_installs_no_trial(tmp_path, monkeypatch):
    """realmodes.start: the build takes seconds; a Stop that lands in it holds the machine, and the trial (its way home, clock, meter, record)
    is not installed over that Hold (its Work, asked under the tick's lock: RealLive.check_install)."""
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
        async with emu_server(booted=True, camera="emu") as (c, hub, live):
            a = await _enabled(c, hub, live)
            await a.send_str(json.dumps({"type": "mode", "mode": "balance", "secs": 10}))
            await until(entered.is_set, 120)
            await a.send_str(json.dumps({"type": "power", "action": "stop"}))
            await until(lambda: live.session.status().state != "on", 30)
            go.set()
            assert "a Stop came" in (await next_msg(a, "refused", re="mode"))["message"]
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
            a = await _enabled(c, hub, live)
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
        async with emu_server(booted=True, camera="emu") as (c, hub, live):
            a = await _enabled(c, hub, live)
            start = json.dumps({"type": "mode", "mode": "balance", "secs": 4})
            await a.send_str(start)
            await until(lambda: live.trials.trial is not None, 120)
            s, trial = live.session, live.trials.trial
            mode = cast(Balance, s.host.mode)
            await until(lambda: s.host.t >= trial.t0 + trial.secs - 0.2, 60)
            assert np.abs(s.host.setpoint - mode.base).max() > 1.0, s.host.setpoint  # tilted while it balances
            await until(lambda: mode.ending, 60)
            tilted, moved, ask = s.host.setpoint.copy(), threading.Event(), realmodes.ask_way_home

            def planned_meanwhile(*args, **kw):  # (a plan made before the plate moves is a good one: it would start)
                way = ask(*args, **kw)
                assert moved.wait(60)
                return way

            monkeypatch.setattr(realmodes, "ask_way_home", planned_meanwhile)
            await a.send_str(start)
            await until(lambda: not np.allclose(s.host.setpoint, tilted), 60)
            moved.set()
            assert (
                "the machine moved while it was certified"
                in (await next_msg(a, "refused", re="mode", timeout=120))["message"]
            )
            await until(lambda: isinstance(s.host.mode, Hold), 60)
            # (level is its tilt, deg: turned about a point below the plate, 0.02 deg of it moves the plate 0.03 mm)
            await until(lambda: np.abs(s.host.setpoint[3:5] - mode.base[3:5]).max() < 0.05, 30)
            assert s.runner.tripped is None and live.trials.trial is None and s.status().state == "on"
            await a.close()

    run(go(), 400)


def test_a_balance_whose_commands_stop_reaching_the_plate_rests_there_and_goes_on_by_itself(tmp_path, monkeypatch):
    """The host is held up mid-balance: the daemon's 50 ms expiry brakes the plate to rest at once and logs it
    (`rt_stream_expired`); no age ends the balance (#2020), and when commands come back the same balance goes on by
    itself to its own end. The expiry's timing on the daemon clock is rtcore/crates/sp2-core/tests/command_age.rs's
    and its logging tests/test_rtclient_clock_offset.py's; this holds only the plate at rest and the balance un-ended,
    asked from outside (the setpoint, the trial, the log)."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))

    async def go():
        async with emu_server(booted=True, camera="emu") as (c, hub, live):
            a = await _enabled(c, hub, live)
            s, link = live.session, live.session.machine
            await a.send_str(json.dumps({"type": "sim", "action": "drop", "xy": [20, 0], "height": 0, "v": [0, 0]}))
            await a.send_str(json.dumps({"type": "mode", "mode": "balance", "secs": 30, "record": "held"}))
            await until(lambda: live.trials.trial is not None, 120)
            await until(
                lambda: (
                    isinstance(s.host.mode, Balance) and s.host.mode.approach is None and s.host.mode.ball is not None
                ),
                120,
            )
            mode = s.host.mode
            t0 = s.host.t
            await until(lambda: s.host.t > t0 + 1.0, 60)
            holds0 = len(link.log.events("watchdog_hold"))

            real_send, held = link.client.send_pose_target, {"drop": False}

            def send(pose, ttl_s):
                return True if held["drop"] else real_send(pose, ttl_s)

            monkeypatch.setattr(link.client, "send_pose_target", send)

            async def held_up(expiries: int) -> None:
                """Commands stop reaching the plate: the stream expires at once, the plate comes to rest and stays
                there, and the balance is not ended."""
                stopped = s.host.t
                await until(lambda: len(link.log.events("rt_stream_expired")) >= expiries, 60)
                assert s.host.t - stopped < 2.0, "the stream expired long after the commands stopped"
                assert link.stats["stream_expired"] is True, link.stats
                while True:
                    rest, t = s.host.setpoint.copy(), s.host.t
                    await until(lambda t=t: s.host.t > t + 0.3, 60)
                    if np.allclose(s.host.setpoint, rest, atol=0.02):
                        break
                assert s.host.mode is mode and live.trials.trial is not None
                assert len(link.log.events("watchdog_hold")) == holds0

            held["drop"] = True
            await held_up(1)  # held up 0.3 s and more, then commands come back
            held["drop"] = False
            await until(
                lambda: link.stats["stream_expired"] is False and (link.stats["aim_age_ms"] or 999.0) < 50.0, 60
            )
            assert s.host.mode is mode and live.trials.trial is not None  # it went on by itself, un-ended

            held["drop"] = True
            await held_up(2)  # and for good, until commands come back
            held["drop"] = False
            assert (await next_msg(a, "trial", timeout=180))["ended"] == "done"
            assert len(link.log.events("watchdog_hold")) == holds0
            await a.close()

    run(go(), 500)
