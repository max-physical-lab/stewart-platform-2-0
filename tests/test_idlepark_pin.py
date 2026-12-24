"""What lifts the pin of a hold that is not to park by itself (host/served/idlepark.py): something that runs, never a start that moved nothing."""

import pytest

from host.served import idlepark
from tests.test_idlepark import Fake


@pytest.fixture(autouse=True)
def _state(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))


PINS = {
    "a Stop": lambda f: setattr(f.live.stops, "epoch", f.live.stops.epoch + 1),
    "a hold that ran out": lambda f: f.idle.pin("a hold ran out"),
}


@pytest.mark.parametrize("seen", [True, False], ids=["a pass between", "no pass between"])
@pytest.mark.parametrize("pin", PINS.values(), ids=PINS)
def test_a_start_that_moves_nothing_leaves_the_hold_pinned(monkeypatch, pin, seen):
    """A start refused after it was certified, or a plan only asked to be seen: the plate parked by itself after a Stop."""
    f = Fake(monkeypatch)
    f.idle.watch()
    pin(f)
    if seen:
        f.idle.watch()
    f.live.planning = object()
    f.idle.watch()
    f.idle.watch()
    f.live.planning = None
    assert f.after(idlepark.PARK_AFTER * 2) == [] and f.said()["why_not"]
    f.restart()
    assert f.after(idlepark.PARK_AFTER * 2) == [] and f.said()["why_not"]


def test_a_stop_while_a_start_is_certified_pins_the_hold(monkeypatch):
    f = Fake(monkeypatch)
    f.live.planning = object()
    f.idle.watch()
    f.live.stops.epoch, f.live.planning = 1, None
    assert f.after(idlepark.PARK_AFTER * 2) == [] and "Stop" in f.said()["why_not"]


@pytest.mark.parametrize("pin", PINS.values(), ids=PINS)
def test_a_start_that_moves_lifts_the_pin(monkeypatch, pin):
    f = Fake(monkeypatch)
    f.idle.watch()
    pin(f)
    f.live.planning = object()
    f.idle.watch()
    f.live.planning, f.live.trials.trial = None, object()
    f.idle.watch()
    f.live.trials.trial = None
    assert len(f.after(idlepark.PARK_AFTER)) == 1


def test_a_stop_a_pass_sees_before_the_motion_has_ended_pins_the_hold(monkeypatch):
    f = Fake(monkeypatch)
    f.live.trials.trial = object()
    f.idle.watch()
    f.live.stops.epoch = 1
    f.idle.watch()
    f.live.trials.trial = None
    assert f.after(idlepark.PARK_AFTER * 2) == [] and "Stop" in f.said()["why_not"]


def test_a_stop_before_a_later_motion_does_not_pin_the_hold_after_it(monkeypatch):
    f = Fake(monkeypatch)
    for stops in (0, 1):  # (the Stop comes between the two motions, and no pass sees it before the second runs)
        f.live.stops.epoch, f.live.trials.trial = stops, object()
        f.idle.watch()
        f.live.trials.trial = None
        f.idle.watch()
    assert len(f.after(idlepark.PARK_AFTER)) == 1


def test_a_start_that_is_refused_begins_the_wait_anew(monkeypatch):
    f = Fake(monkeypatch)
    assert f.after(idlepark.PARK_AFTER - 1) == []
    f.live.planning = object()
    f.idle.watch()
    f.live.planning = None
    assert f.after(idlepark.PARK_AFTER - 1) == [] and f.after(1) == [(None, {})]
