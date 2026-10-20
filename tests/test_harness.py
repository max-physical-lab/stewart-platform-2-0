"""The test harness's own contracts (tests/conftest.py): a check skipped on stale inputs is never
silent, and SP2_STRICT_SKIPS=1 (tools/felix-test.sh) turns it into a failed run."""

import threading
from types import SimpleNamespace
from typing import cast

import numpy as np
import pytest

from host import clock
from host.live import Live
from tests import conftest, jsfixture, session


def _report(reason: str, node="tests/test_x.py::test_y"):
    return SimpleNamespace(nodeid=node, longrepr=("tests/test_x.py", 3, f"Skipped: {reason}"))


def _reporter(*skipped):
    lines = []
    return SimpleNamespace(stats={"skipped": list(skipped)}, write_line=lambda s, **kw: lines.append(s),
                           section=lambda title, **kw: lines.append(f"[{title}]"), lines=lines)


def test_skip_stale_is_the_one_reason_the_summary_looks_for():
    with pytest.raises(pytest.skip.Exception, match=conftest.STALE):
        conftest.skip_stale("meshes changed")
    ordinary, stale = _report("needs a display"), _report(f"{conftest.STALE}: JS parity: meshes changed")
    assert conftest._stale(_reporter(ordinary)) == [] and conftest._stale(_reporter(ordinary, stale)) == [stale]


def test_the_summary_names_each_stale_skip_and_why():
    r = _reporter(_report(f"{conftest.STALE}: JS parity: servo changed since the JS was frozen"), _report("other"))
    conftest.pytest_terminal_summary(r)
    assert r.lines[0].startswith("[checks NOT RUN") and len(r.lines) == 2
    assert "test_y: JS parity: servo changed" in r.lines[1] and "STALE" not in r.lines[1]
    quiet = _reporter(_report("other"))
    conftest.pytest_terminal_summary(quiet)
    assert quiet.lines == []


@pytest.mark.parametrize(("strict", "stale", "worker", "want"), [
    ("1", True, False, pytest.ExitCode.TESTS_FAILED),
    ("", True, False, pytest.ExitCode.OK),  # not asked for: reported, not failed
    ("1", False, False, pytest.ExitCode.OK),
    ("1", True, True, pytest.ExitCode.OK),  # an xdist worker: the controller decides
])
def test_strict_skips_fail_the_run(monkeypatch, strict, stale, worker, want):
    monkeypatch.setenv("SP2_STRICT_SKIPS", strict)
    reporter = _reporter(*([_report(f"{conftest.STALE}: x")] if stale else []))
    config = SimpleNamespace(pluginmanager=SimpleNamespace(get_plugin=lambda name: reporter))
    if worker:
        config.workerinput = {}
    session = SimpleNamespace(config=config, exitstatus=pytest.ExitCode.OK)
    conftest.pytest_sessionfinish(session, pytest.ExitCode.OK)
    assert session.exitstatus == want


def test_a_changed_input_skips_a_js_fixture_loudly(monkeypatch):
    monkeypatch.setitem(jsfixture.INPUTS, "rig", lambda: "not the recorded one")
    with pytest.raises(pytest.skip.Exception, match=f"{conftest.STALE}: JS parity: rig changed since the JS was frozen at"):
        jsfixture.load("built_params", "rig")


def test_the_frozen_servo_is_the_one_the_fixtures_were_recorded_on():
    """servo_frozen.json is what the fixtures were keyed on (mech/servo_fit.py of dd60aa5 rebuilt it: params
    3d296dbd…, fixed 0b351650…): an edit to it retires every JS-parity test that keys the servo."""
    import json  # noqa: PLC0415
    for name in ("servo_trace", "mech", "fullmodel", "coverage_study", "rigid_sim"):
        key = json.loads((jsfixture.FIXTURES / f"{name}.json").read_text())["key"]
        assert key["servo"] == jsfixture.INPUTS["servo"](), name
    assert json.loads((jsfixture.FIXTURES / "rigid_sim.json").read_text())["key"]["servo_fixed"] == jsfixture.INPUTS["servo_fixed"]()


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
    assert session.drive(cast(Live, mine), 3 * clock.TICK) == {} and mine.log[-1] == "frame"
    want = ["commands park" + (" error" if mode == "balance" else "") + " advance power"] + ["commands advance power"] * 2
    assert loop.chunks() == want and mine.chunks() == want
    assert np.all(np.diff([0.0, *mine.times]) <= clock.TICK + 1e-12) and mine.times[-1] == pytest.approx(3 * clock.TICK)
    assert np.all(np.diff([0.0, *loop.times]) <= clock.MAX_CHUNK + 1e-12)
    zero = Spy(mode)
    session.drive(cast(Live, zero), 0.0)  # always one pass: what is waiting is applied
    assert zero.chunks() == [want[0]] and zero.log[-1] == "frame"


def test_a_stopped_session_leaves_no_wall_child_and_a_left_one_is_counted(monkeypatch):
    kid = SimpleNamespace(name="wall")
    other = SimpleNamespace(name="certify")
    monkeypatch.setattr("multiprocessing.active_children", lambda: [kid, other])
    assert conftest._walls() == [kid]
