"""The skip monitor (host/skipmonitor.py), with no camera, no judge child and no machine (06 P3.7a): when it checks, what it logs, what it
does with a verdict while `apply` is not wired, and that a failing camera does not end the session."""

from __future__ import annotations

import json
import time
from types import SimpleNamespace

import numpy as np

from host import skipmonitor as sm
from host.skipmonitor import SkipMonitor, due

HOME = np.zeros(6)


def away(deg: float, leg: int = 0) -> np.ndarray:
    q = np.zeros(6)
    q[leg] = np.radians(deg)
    return q


def test_due_once_per_arrival():
    ok, checked = due("off", HOME, False, False)
    assert ok and checked
    ok, checked = due("off", HOME, False, checked)
    assert not ok  # the same arrival: checked once
    ok, checked = due("off", away(3.0), False, checked)
    assert not ok and not checked  # a crank 3° out (past LEAVE) re-arms the check
    ok, _ = due("off", HOME, False, checked)
    assert ok  # the next arrival


def test_a_small_wobble_does_not_rearm():
    _, checked = due("off", HOME, False, False)
    ok, checked = due("off", away(1.0), False, checked)  # 1° is under LEAVE (2°): still the same arrival
    assert not ok and checked


def test_not_due_while_on_busy_or_away_from_home():
    assert due("on", HOME, False, False) == (False, False)  # the drives on: the legs are not at rest
    assert due("off", HOME, True, False) == (False, False)  # a run, a ramp, a script or a board record going
    assert due("off", away(0.6), False, False)[0] is False  # past HOME_TOL (0.5°): not at pose 0


class _Machine:
    def __init__(self, q, state="off", fail: str | None = None):
        self.q, self.state, self.fail = q, state, fail

    def status(self):
        if self.fail:
            raise RuntimeError(self.fail)
        return SimpleNamespace(state=self.state, q=np.asarray(self.q, float))


def _live(q=HOME, state="off", fail: str | None = None, mode="hold"):
    session = SimpleNamespace(machine=_Machine(q, state, fail), calib=SimpleNamespace(zero_error=np.zeros(6)), mode=mode)
    return SimpleNamespace(session=session, crank=None)


class _Call:
    def __init__(self, value):
        self.value = value

    def result(self):
        return self.value


class _Worker:
    """Answers `judge` with a fixed verdict (the child's judge, the same keys)."""

    def __init__(self, e_deg, rms_px=0.2, bad=None):
        self.v = {"e_deg": list(e_deg), "rms_px": rms_px, "corners": 40, "bad": [] if bad is None else bad, "q_rad": [0.0] * 6, "mono": 1.0}
        self.calls: list = []

    def call(self, name, *args):
        self.calls.append((name, args))
        return _Call(dict(self.v))

    def close(self):
        pass


STILL = {"q": [0.0] * 6, "ids": list(range(20)), "px": [[0.0, 0.0]] * 20, "mono": 1.0, "frames": 8}
SKIP_LEG2 = [0.0, 0.0, 1.125, 0.0, 0.0, 0.0]  # a whole stage-1 tooth on leg 2


def _monitor(tmp_path, live, worker):
    mon = SkipMonitor(live, "rig.json", store_path="calib.json", log_dir=tmp_path, worker=worker)
    mon.acquire = lambda frames=sm.FRAMES: dict(STILL)  # both stills: the same still (not moved between them)
    return mon


def _rows(tmp_path):
    return [json.loads(ln) for ln in (tmp_path / sm.LOG).read_text().splitlines()]


def test_detects_and_logs_without_apply(tmp_path):
    mon = _monitor(tmp_path, _live(), _Worker(SKIP_LEG2, bad=[2]))
    d = mon.check("off")
    assert d.action == "apply" and d.legs == (2,)  # two trusted stills agree: the decision is apply
    assert mon.last is not None and mon.last["action"] == "apply" and mon.pending is None  # apply is off: logged, nothing requested
    assert _rows(tmp_path)[-1]["legs"] == [2] and _rows(tmp_path)[-1]["action"] == "apply"


def test_a_single_untrusted_still_never_applies(tmp_path):
    worker = _Worker(SKIP_LEG2, rms_px=5.0, bad=[])  # rms above TRUST_PX: not judged (the child leaves `bad` empty)
    mon = _monitor(tmp_path, _live(), worker)
    assert mon.check("off").action == "untrusted"  # rms above TRUST_PX: never applied from it


def test_apply_on_is_logged_not_written_until_the_zero_source_exists(tmp_path):
    mon = _monitor(tmp_path, _live(), _Worker(SKIP_LEG2, bad=[2]))
    mon.set(apply=True)
    assert mon.check("off").action == "apply"
    assert mon.last is not None and mon.last["action"] == "apply_not_wired" and mon.pending is None


def test_the_monitor_holds_no_stills_when_camd_gives_none(tmp_path):
    mon = _monitor(tmp_path, _live(), _Worker(SKIP_LEG2, bad=[2]))
    mon.acquire = lambda frames=sm.FRAMES: None
    assert mon.check("off").action == "no_still"


def test_a_failing_camera_or_machine_does_not_end_the_monitor(tmp_path):
    mon = _monitor(tmp_path, _live(fail="status broke"), _Worker(SKIP_LEG2, bad=[2]))
    mon.set(on=True)
    mon.start()
    time.sleep(0.5)
    try:
        assert mon._thread.is_alive()  # the thread survives its own errors
        assert mon.error and "status broke" in mon.error
    finally:
        mon.stop()
        mon._thread.join(2.0)
    assert not mon._thread.is_alive()
