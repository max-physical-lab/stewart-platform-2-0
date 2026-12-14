"""host/camera/visionzero.py: Calibrate from the camera. Two trusted stills that agree give the truth (read + e); the legs off by
zerocheck.threshold() or more (the camera model's own error; a smaller offset is reported, not written: #878) are
re-zeroed through calwrites.zero_from_truth (the one rezero), and a third still checks them. Stills that disagree, or no trusted still, apply nothing.
The stills and the re-zero are faked (no camera, no machine here)."""

from types import SimpleNamespace

import itertools
import threading

import numpy as np
import pytest

from host.calrun import trusted
from host.calrun.zerocheck import threshold
from host.camera import visionzero
from host.served import realturn
from tests.livestub import live_stub, session_stub


class OwnLock:
    """A re-entrant lock that knows whether the calling thread holds it (round 19 #218: the re-zero is written under the runner's lock)."""

    def __init__(self):
        self._l, self._owner = threading.RLock(), None

    def __enter__(self):
        self._l.acquire()
        self._owner = threading.get_ident()
        return self

    def __exit__(self, *exc):
        self._owner = None
        self._l.release()

    def owned(self) -> bool:
        return self._owner == threading.get_ident()


def _row(e, read=(10.0, -10.0, 10.0, -10.0, 10.0, -10.0), ok=True, trusted=True):
    return {"ok": ok, "trusted": trusted, "e_deg": list(e), "read_deg": list(read), "rms_px": 0.5, "why": None if ok else "board not detected"}


class Fake:
    def __init__(self, rows, calib_path):
        self.rows, self.steps, self.recorded = list(rows), [], []
        # (the session's own calibration file, as realsession names it: the camera model reads it; nothing is written to it)
        self.reads = [np.zeros(6)]  # the looks' reads in turn (the last one stays): all finite, no leg waits
        machine = SimpleNamespace(status=lambda: SimpleNamespace(q=self.reads.pop(0) if len(self.reads) > 1 else self.reads[0]))
        now = itertools.count()
        clock = SimpleNamespace(now=lambda: float(next(now)), sleep=lambda s: None)  # (each look of the clock is 1 s on)
        calib = SimpleNamespace(rev=7, legmap=(0, 1, 2, 3, 4, 5), sign=(1,) * 6, turns=(0,) * 6, zero=(0.0,) * 6)
        session = session_stub(calib=calib, calib_path=str(calib_path), geom=None, turns=realturn.Turns(), machine=machine, clock=clock)
        session.runner.lock = OwnLock()
        self.live = live_stub(session=session, stops=None)  # (no Stop admission: no Stop can void it)

    def one(self):
        return self.rows.pop(0)

    def record(self, row):
        self.recorded.append(row)

    def step(self, step, k, n):
        self.steps.append(step)

    def stopping(self):
        return False  # (no stop came: the job writes)


def test_the_legs_off_are_re_zeroed_to_the_mean_truth_and_checked(monkeypatch, tmp_path):
    off = (0.1, -0.2, 0.0, 1.2, -21.7, -3.2)  # (leg 3: past LIMIT, inside the camera model's own error)
    calls = []
    monkeypatch.setattr(
        visionzero.calwrites,
        "zero_from_truth",
        lambda s, legs, truth, rev, kf, src, _lt, origin=None, stops=None, epoch=None: calls.append((legs, truth, rev, kf)) or {"rev": 8, "turns": {4: 1}},
    )
    vc = Fake([_row(off), _row(off), _row((0.1, -0.2, 0.0, 1.2, 0.2, -0.1))], tmp_path / "calib.json")
    r = visionzero.calibrate(vc)
    ((legs, truth, rev, kf),) = calls
    assert legs == [4, 5] and rev == 7 and not kf  # (|e| ≥ threshold() only; the file's rev at the apply; the full truth, not a whole turn)
    assert truth[4] == pytest.approx(10.0 - 21.7) and truth[5] == pytest.approx(-10.0 - 3.2)
    assert "legs [3] read" in r["msg"] and "not written" in r["msg"]
    assert r["ok"] and r["rev"] == 8 and "each now within" in r["msg"] and len(vc.recorded) == 3
    assert vc.steps[:2] == ["still 1 of 2", "still 2 of 2"] and "apply" in vc.steps and "verify" in vc.steps


def test_stills_on_the_stickers_write_whole_turns_only_and_keep_each_fraction(monkeypatch, tmp_path):
    """#1030: the board off, the stickers place the plate; their error against the board is not yet measured, so a Calibrate from them takes
    the whole turn only (the IMU's blind spot: three alternating legs a tooth off) and leaves a leg a few degrees off to the board."""
    off = (22.6, 0.3, -22.4, 3.0, 22.5, 0.1)  # (legs 0, 2, 4 a whole turn off; leg 3 past threshold(), not a turn)
    calls = []
    monkeypatch.setattr(
        visionzero.calwrites,
        "zero_from_truth",
        lambda s, legs, truth, rev, kf, src, _lt, origin=None, stops=None, epoch=None: calls.append((legs, kf)) or {"rev": 8, "turns": {0: 1, 2: -1, 4: 1}},
    )
    stick = {"target": "stickers"}
    vc = Fake([{**_row(off), **stick}, {**_row(off), **stick}, {**_row((0.1, 0.3, 0.1, 3.0, 0.0, 0.1)), **stick}], tmp_path / "calib.json")
    r = visionzero.calibrate(vc)
    assert calls == [([0, 2, 4], True)]  # (the half turn picks the legs; keep_fraction: the encoder's fraction stays)
    assert r["ok"] and "legs [3] read" in r["msg"] and "the fraction is the board's" in r["msg"]


def _writes_between_stills(vc, **change):
    """The calibration as another writer leaves it between the two stills (`change`: the fields it rewrote)."""
    take = vc.one

    def one():
        row = take()
        if len(vc.rows) == 1:  # (the second still: one row is left, the verify)
            vc.live.session.calib.__dict__.update(change)
        return row

    vc.one = one


def test_a_marker_write_between_the_stills_does_not_void_them_but_a_new_zero_does(monkeypatch, tmp_path):
    off = (0.1, -0.2, 0.0, 0.3, -21.7, -1.2)
    calls = []
    monkeypatch.setattr(
        visionzero.calwrites,
        "zero_from_truth",
        lambda s, legs, truth, rev, kf, src, _lt, origin=None, stops=None, epoch=None: calls.append(rev) or {"rev": 9, "turns": {}},
    )
    vc = Fake([_row(off), _row(off), _row((0.0,) * 6)], tmp_path / "calib.json")
    _writes_between_stills(vc, rev=8)  # (the slip guard's zeros marker: the file's rev moves, the frame does not)
    assert visionzero.calibrate(vc)["ok"] and calls == [8]
    vc = Fake([_row(off), _row(off), _row((0.0,) * 6)], tmp_path / "calib.json")
    _writes_between_stills(vc, rev=8, turns=(1, 0, 0, 0, 0, 0))
    r = visionzero.calibrate(vc)
    assert not r["ok"] and "measure again" in r["msg"] and calls == [8]


def test_the_re_zero_stage_runs_without_the_runner_lock(monkeypatch, tmp_path):
    """The stills and the re-zero's stage run without the runner's lock (#230: the lock is taken only for the O(1) Stop check and publish)."""
    off = (0.1, -0.2, 0.0, 0.3, -21.7, -1.2)
    owned = []

    def fake(s, legs, truth, rev, kf, src, _lt, origin=None, stops=None, epoch=None):
        owned.append(s.runner.lock.owned())
        return {"rev": 8, "turns": {4: 1}}

    monkeypatch.setattr(visionzero.calwrites, "zero_from_truth", fake)
    vc = Fake([_row(off), _row(off), _row((0.1, -0.2, 0.0, 0.3, 0.2, -0.1))], tmp_path / "calib.json")
    visionzero.calibrate(vc)
    assert owned == [False], "the re-zero's stage held the runner's lock (#230)"


def test_disagreeing_stills_or_none_trusted_apply_nothing(monkeypatch, tmp_path):
    monkeypatch.setattr(visionzero.calwrites, "zero_from_truth", lambda *a: pytest.fail("nothing may be applied"))
    calib = tmp_path / "calib.json"
    r = visionzero.calibrate(Fake([_row((0, 0, 0, 0, -21.7, 0)), _row((0, 0, 0, 0, -20.0, 0))], calib))
    assert not r["ok"] and "disagree" in r["msg"]
    bad = _row((0,) * 6, ok=False)
    r = visionzero.calibrate(Fake([bad] * trusted.TRIES, calib))
    assert not r["ok"] and "no trusted still" in r["msg"]
    r = visionzero.calibrate(Fake([_row((0.1,) * 6), _row((0.1,) * 6)], calib))
    assert r["ok"] and r["legs"] == [] and str(threshold()) in r["msg"]


def test_it_lets_a_slipped_leg_be_read_waits_for_it_then_confirms_it(monkeypatch, tmp_path):
    """A leg the camera disagrees with (a slipped gear) has no read until it is relabelled, and a still needs every read: the job allows the
    relabel (Turns.rezeroing) while it waits, and confirms the legs its verify still agrees with."""
    monkeypatch.setattr(visionzero.calwrites, "zero_from_truth", lambda *a, **k: {"rev": 8, "turns": {}})
    off = (0.1, -9.7, 0.0, 0.3, 0.2, -0.1)
    vc = Fake([_row(off), _row(off), _row((0.1,) * 6)], tmp_path / "calib.json")
    turns, seen = vc.live.session.turns, []
    turns.unconfirmed[1] = "leg 1: slipped"
    unread = np.array([0.0, np.nan, 0.0, 0.0, 0.0, 0.0])
    vc.reads = [unread, unread, np.zeros(6)]
    vc.step = lambda step, k, n: seen.append(turns.rezeroing)
    r = visionzero.calibrate(vc)
    assert r["ok"] and seen and all(seen) and not turns.rezeroing and 1 in turns.verified and not turns.unconfirmed


def test_a_leg_that_never_reads_refuses_the_job_naming_why(tmp_path):
    vc = Fake([], tmp_path / "calib.json")
    vc.reads = [np.array([0.0, np.nan, 0.0, 0.0, 0.0, 0.0])]
    vc.live.session.turns.refused[1] = "leg 1: no fresh trusted camera pose"
    r = visionzero.calibrate(vc)
    assert not r["ok"] and "[1]" in r["msg"] and "no fresh trusted camera pose" in r["msg"] and not vc.live.session.turns.rezeroing
