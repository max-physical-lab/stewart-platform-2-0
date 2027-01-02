"""#1117 on the hold that ends a move: a verdict that cannot be read does not skip what the hold does after it (the trial's finish, the recording's
save, the idle park's pin), and what the pin says of `park` is what the driving gate does (host/cal/zerogate.py drive_gate)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from hwc.motor.linkvocab import Status
from host.served import realmove, reallive, realwatch
from hwc.serve.machine.modes import cut
from hwc.serve.machine.modes import Hold
from tests.livestub import LeaseStub, host_stub, real_live, runner_stub, session_stub
from tests.manualclock import ManualClock
from tests.test_move_jobs import running


def _live(monkeypatch, log: list):
    live: Any = real_live(None, lambda m: None)
    go: Any = realmove.Go(SimpleNamespace(T=1.0))
    live.session = session_stub(
        host=host_stub(mode=go, t=1.0),
        runner=runner_stub(since=lambda mark: {"overruns": 0, "ticks": 1}, clock=SimpleNamespace(now=lambda: 2.0)),
        mode="move",
        log=SimpleNamespace(add=lambda kind, **f: log.append(kind)),
    )
    live.spec = SimpleNamespace(kind="real")
    live.trials.trial = SimpleNamespace(over=lambda t: False, mode="balance", record=None)
    live.trials.mark = 0
    return live


@pytest.mark.parametrize("error", [ValueError, RuntimeError, OSError, AssertionError], ids=lambda e: e.__name__)
def test_an_unreadable_move_verdict_does_not_skip_the_rest_of_the_hold(monkeypatch, error):
    def unread(s, go):
        raise error("the verdict could not be read")

    monkeypatch.setattr(realmove, "ended", unread)
    finished: list[int] = []
    pins: list[str] = []
    log: list[str] = []
    live = _live(monkeypatch, log)
    live.trials.finishes = SimpleNamespace(run=lambda write: finished.append(1))
    live.idle = SimpleNamespace(pin=pins.append, moved=None)
    reallive.RealLive.hold(cast(Any, live), why="stopped by the page")
    assert finished == [1], "the trial's finish was skipped"
    assert len(pins) == 1 and "stale" in pins[0], pins
    assert "move_end_unread" in log


def test_what_the_pin_says_of_park_is_what_the_gate_refuses():
    pins: list[str] = []
    realmove.pin_unfinished(SimpleNamespace(pin=pins.append), {"outcome": "short", "t": 1.0})
    said = pins[0]
    assert "short" in said and "park" in said
    for cause in ("doubted zero", "Enable hold", "stalled host"):
        assert cause in said, f"{cause!r} is a cause the driving gate refuses a move for, and the pin does not say it"


FAULT = "leg 1: drive does not follow F5 (reads within 0.16 deg for 300 ms, target moved 1.72 deg)"


def _faulted(s):
    s.host.power = "fault"
    s.machine.status = lambda: Status(np.zeros(6), np.zeros(6), state="fault", fault=FAULT)


def _host_silence(s):
    s.machine.motion_hold = lambda: 3


def _guard_trip(s):
    s.runner.trips, s.runner.tripped = 1, "leg 2: stall trip (0x9D)"


def _leader_left(s):
    s.host.t = 5.0  # (the certified move ran on to its end)


@pytest.mark.parametrize(
    "happens, why",
    [
        (_faulted, FAULT),
        (_host_silence, "the G474 holds after a host silence (hold 3)"),
        (_guard_trip, "guard trip: leg 2: stall trip (0x9D)"),
        (_leader_left, "page #1 no longer leads"),
    ],
    ids=["fault", "G474 hold", "guard trip", "leader left"],
)
def test_the_frames_moved_keeps_what_ended_the_move_after_it_is_cleared(tmp_path, happens, why):
    """#1864: a client that was not connected read `short` with no reason once `power enable` had cleared the board's fault. Through the watchdog's
    own pass (realwatch.watch)."""
    go, s, live = running(tmp_path)
    live.started_by = 1
    live.lease = LeaseStub(holder=None if happens is _leader_left else 1)
    s.host.t = 0.5  # (under way)
    happens(s)
    realwatch.watch(live)
    assert isinstance(s.host.mode, Hold) and why in live.idle.moved["why"]
    assert live.idle.moved["why"] == live.jobs.record(go.job)["evidence"][-1]["why"]
    s.machine.status = lambda: Status(np.zeros(6), np.zeros(6), state="on")
    realwatch.watch(live)
    assert why in live.idle.moved["why"]


def test_the_reason_a_command_gave_stands_over_the_hold_that_follows_it(tmp_path):
    _go, s, live = running(tmp_path)
    cut(s.host, "recalibrate: stopped: job stop by page #3")
    live.hold("the hold on the bench ran out")
    assert live.idle.moved["why"] == "recalibrate: stopped: job stop by page #3"


@pytest.mark.parametrize(
    ("delay", "one_leg", "outcome"),
    [(0, 0, "done"), (0, 0.099, "done"), (0, 0.101, "stale"), (0, np.nan, "stale"), (5, 0, "stale")],
)
def test_a_move_that_ran_its_length_gives_no_reason(tmp_path, delay, one_leg, outcome):
    _go, s, live = running(tmp_path)
    s.runner.clock = ManualClock(s.host.t + delay)
    s.host.enc.t[3] -= one_leg
    live.hold()
    assert live.idle.moved["outcome"] == outcome and "why" not in live.idle.moved
