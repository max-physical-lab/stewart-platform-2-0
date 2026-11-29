"""The test harness's own contracts: a JS fixture whose inputs moved fails the run, naming them."""

import json
import threading
from types import SimpleNamespace
from typing import cast

import numpy as np
import pytest

from host import clock
from host.live import Live
from tests import conftest, jsfixture, session


def test_a_changed_input_fails_a_js_fixture_naming_it(monkeypatch):
    monkeypatch.setitem(jsfixture.INPUTS, "servo", lambda: "not the recorded one")
    with pytest.raises(pytest.fail.Exception, match="JS parity: .*servo.* changed since the JS was frozen at"):
        jsfixture.load("servo_trace", "servo", cmds=[], T=0, load=0)


def test_the_frozen_servo_is_the_one_the_fixtures_were_recorded_on():
    """servo_frozen.json is what servo_trace was keyed on (mech/servo_fit.py of dd60aa5 rebuilt it: params
    3d296dbd…): an edit to it fails the test that reads the trace."""
    key = json.loads((jsfixture.FIXTURES / "servo_trace.json").read_text())["key"]
    assert key["servo"] == jsfixture.INPUTS["servo"]()


class Spy:
    """What clock.run and session.drive touch of a Live, logging the calls; the plant is a clock the runner moves."""

    def __init__(self, mode: str, stop_after: int | None = None):
        self.log, self.times, self.k, self.cost, self.mode = [], [], 1.0, None, mode
        self.stop_after, self._stop, self.gate = stop_after, threading.Event(), SimpleNamespace(open=True)
        self.plant = SimpleNamespace(t=0.0, placed=True, hits=np.array([1e3, 1e3, -1.0]), table=0.0,
                                     ball=SimpleNamespace(radius=0.02), park_ball=lambda: self.log.append("park"))
        self.runner = SimpleNamespace(advance=self._advance)
        self.rt_sim = self.rt_wall = self.rt_adv = self.rt_over = self.rt_emit = 0.0
        self.rt_chunks = 0

    def _advance(self, t):
        self.log.append("advance")
        self.times.append(t)
        self.plant.t = t
        if self.stop_after and self.log.count("advance") >= self.stop_after:
            self._stop.set()

    def _commands(self):
        self.log.append("commands")

    def _power(self):
        self.log.append("power")

    def _frame(self):
        self.log.append("frame")
        return {}

    def emit(self, msg):
        self.log.append(msg["type"] if msg["type"] == "error" else "emit")

    def chunks(self):  # the calls of each chunk; the frames (clock.run: every 1/60 s of wall, drive: at its end) apart
        out = " ".join(c for c in self.log if c not in ("frame", "emit")).replace(" commands", "|commands")
        return out.split("|")


@pytest.mark.parametrize("mode", ["balance", "move"])
def test_drive_spends_time_as_the_session_loop_does(mode):
    """tests/session.py drive is clock.run's chunk: commands, a fallen ball parked (and told, in Balance),
    the plant advanced, the power followed; its chunks no longer than the loop's pace at real time."""
    loop = Spy(mode, stop_after=3)
    t = threading.Thread(target=clock.run, args=(loop,))
    t.start()
    t.join(10)
    assert not t.is_alive()
    mine = Spy(mode)
    assert session.drive(cast(Live, mine), 3 * clock.CLOCK_CHUNK_S) == {} and mine.log[-1] == "frame"
    want = ["commands park" + (" error" if mode == "balance" else "") + " advance power"] + ["commands advance power"] * 2
    assert loop.chunks() == want and mine.chunks() == want
    assert np.all(np.diff([0.0, *mine.times]) <= clock.CLOCK_CHUNK_S + 1e-12) and mine.times[-1] == pytest.approx(3 * clock.CLOCK_CHUNK_S)
    assert np.all(np.diff([0.0, *loop.times]) <= clock.MAX_CHUNK + 1e-12)
    zero = Spy(mode)
    session.drive(cast(Live, zero), 0.0)  # always one pass: what is waiting is applied
    assert zero.chunks() == [want[0]] and zero.log[-1] == "frame"


def test_a_stopped_session_leaves_no_wall_child_and_a_left_one_is_counted(monkeypatch):
    kid = SimpleNamespace(name="wall")
    other = SimpleNamespace(name="certify")
    monkeypatch.setattr("multiprocessing.active_children", lambda: [kid, other])
    assert conftest._walls() == [kid]
