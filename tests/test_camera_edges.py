"""The edges of a held camera's life one at a time (#1970): what a connection that broke, was never answered or was closed leaves to the next one.
The camd is a fake socket (tests/camdfake.py); no hub threads, so each step is where the test puts it."""

from __future__ import annotations

import time
from typing import Any, cast

import pytest

from host.served import realmodes, realsensor
from host.served.realsensor import RealSensor
from host.session.host import Hold as HoldMode
from tests.camdfake import Camd, frames, lazy, silent_after, until
from tests.test_balance_start import _refuse, _with_camera
from tests.test_camera_life import BROKE, Hub, readers


def _sensor(camd: Camd) -> RealSensor:
    return RealSensor(lazy(camd), cast(Any, None), time.monotonic)


def _first_then(first, then):
    """The lines of the first connection, then those of every later one."""
    left = [first]
    return lambda: (left.pop() if left else then)()


def test_a_camera_that_breaks_before_its_first_frame_is_dead_not_opening():
    camd = Camd(silent_after(0))
    rs = _sensor(camd)
    hold = rs.hold()
    assert until(lambda: camd.subscribers == 1 and rs.sensor.sock is not None) and rs.state == "opening"
    camd.drop()
    assert until(lambda: rs.fault is not None)
    assert (rs.state, rs.fault, rs.wait_ready()) == ("dead", BROKE, BROKE)
    hold.release()
    assert (rs.state, rs.fault) == ("idle", None)
    rs.close()


def test_a_broken_connection_leaves_the_next_one_no_frame_no_spot_and_no_first_frame():
    camd = Camd(_first_then(frames, silent_after(0)))
    rs = _sensor(camd)
    hold = rs.hold()
    assert rs.sensor.wait(3)
    rs.still = object()
    camd.drop()
    assert until(lambda: rs.fault is not None)
    hold.release()
    assert rs.sensor.update() == [], "frames nobody had taken"
    again = rs.hold()
    assert rs.still is None, "a new detector knows no spot yet"
    assert until(lambda: camd.subscribers == 1 and rs.sensor.sock is not None)
    assert rs.state == "opening", "it has sent no frame"
    again.release()
    rs.close()


def test_a_frame_read_as_its_connection_closes_reaches_nobody():
    camd = Camd(silent_after(0))
    rs = _sensor(camd)
    hold = rs.hold()
    assert until(lambda: rs.sensor.sock is not None)
    late = {"k": 1, "t": time.monotonic(), "ready": time.monotonic(), "px": None, "d_px": None, "conf": None, "mode": "track", "lum": 100.0}
    rs.sensor._frame(late, rs.sensor.gen - 1)
    assert rs.sensor.update() == [] and rs.state == "opening"
    hold.release()
    rs.close()


def test_an_open_that_failed_is_not_the_next_ones_answer():
    camd = Camd()
    rs = _sensor(camd)
    path, rs.sensor.path = rs.sensor.path, rs.sensor.path + ".gone"
    hold = rs.hold()
    assert "FileNotFoundError" in str(rs.wait_ready())
    hold.release()
    rs.sensor.path = path
    again = rs.hold()
    assert rs.wait_ready() is None
    again.release()
    rs.close()


def test_a_closed_session_keeps_no_look_and_no_connection():
    camd = Camd()
    rs = _sensor(camd)
    rs.linger(rs.hold(run=False))
    assert rs.sensor.wait(1)
    timer = rs.lingering[0]
    rs.close()
    assert rs.lingering is None and timer.finished.is_set() and rs.sensor.wants == 0
    assert until(lambda: not readers() and camd.subscribers == 0)


def test_a_start_that_fails_once_its_trial_runs_leaves_the_trial_its_camera(monkeypatch):
    """The command is refused, the trial it installed balances on: with its camera let go it would do so blind, and with no reason to end."""
    live, cam = _with_camera(monkeypatch)
    live.session.log.add = _refuse("the disk is full")
    with pytest.raises(ValueError, match="the disk is full"):
        realmodes.start(live, "page", {"type": "mode", "mode": "balance"})
    assert live.session.host.mode is not None and live.trials.camera is not None
    assert "release" not in cam.events


def test_the_loss_stops_the_mode_at_the_tick_that_sees_it_with_a_second_run_waiting(monkeypatch):
    """The first tick after the loss: the next trial already holds the camera for its start, and what drives is stopped all the same."""
    hub = Hub(Camd(), monkeypatch)
    assert hub.trial(1) is None
    waiting = hub.rs.hold()
    hub.camd.drop()
    assert until(lambda: hub.rs.fault is not None)
    with hub.runner.lock:
        realsensor.poll_sensor(hub.runner, hub.rs)
    assert isinstance(hub.mode, HoldMode)
    waiting.release()
    hub.live.hold("the test's end")
    hub.rs.close()
    hub.camd.close()
