"""Round 10 B3: the crank trim's file write does not hold the admission lock. The check runs under the admission lock (a Stop admitted
since the command voids it), the store write runs outside it, and the check is repeated after the write: a Stop that came during the write
rolls the file's zero back and refuses the trim, with nothing moved in memory."""

from __future__ import annotations

import threading
import time

import numpy as np
import pytest

from host.calrun import calwrites
from host.cal import calib
from tests.calfixtures import cal_file as _cal_file_fixture
from tests.test_calwrites import Machine, engine, file_of, verb

cal_file = _cal_file_fixture


@pytest.fixture
def slow_save(monkeypatch):
    real = calwrites._save_zero
    state = {"hook": None, "calls": 0}

    def slow(base, zero, reason, geom=None, origin=None):
        state["calls"] += 1
        if state["hook"] is not None:
            state["hook"]()
        time.sleep(0.75)  # a slow store write (a loaded disk: the fullsync median is 10-14 ms; this is the bad case)
        return real(base, zero, reason, geom, origin)

    monkeypatch.setattr(calwrites, "_save_zero", slow)
    return state


def test_a_stop_is_admitted_within_50_ms_while_the_trim_writes(tmp_path, cal_file, slow_save):
    e = engine(tmp_path, Machine(), calib.load(cal_file))
    admission = threading.Lock()
    waited: list[float] = []
    started = threading.Event()

    def stop_admission():
        started.set()
        t = time.monotonic()
        with admission:
            waited.append(time.monotonic() - t)

    def during_write():
        th = threading.Thread(target=stop_admission, daemon=True)
        th.start()
        th.join(2.0)

    slow_save["hook"] = during_write
    assert verb(calwrites.trim, e, 0, 2.0, None, None, admission)["ok"]
    assert started.is_set() and waited, "the Stop's admission was never tried during the write"
    assert waited[0] < 0.05, f"the Stop's admission waited {waited[0]:.3f} s for the trim's file write"


def test_a_stop_admitted_during_the_write_rolls_the_zero_back_and_refuses(tmp_path, cal_file, slow_save):
    e = engine(tmp_path, Machine(), calib.load(cal_file))
    before_file, before_zero = file_of(cal_file)["zero"], e.zero_deg.copy()
    stop = {"n": 0}

    def check():
        if stop["n"] != 0:
            raise ValueError("not run: a Stop came while it was certified")

    def stop_during_write():
        stop["n"] = 1  # a Stop is admitted while the file is being written

    slow_save["hook"] = stop_during_write
    r = verb(calwrites.trim, e, 0, 2.0, None, check, threading.Lock())
    assert not r["ok"] and "Stop" in r["msg"], r
    assert np.array_equal(e.zero_deg, before_zero), "the zero moved in memory although the Stop voided the trim"
    after = file_of(cal_file)["zero"]
    assert after[0] == pytest.approx(before_file[0]), "the file keeps the zero the Stop voided"
    assert slow_save["calls"] == 2, "the rollback write did not run"
    assert e.s.calib.rev == file_of(cal_file)["rev"], "the session's calibration rev does not follow the rolled-back file"
    slow_save["hook"], stop["n"] = None, 0
    assert verb(calwrites.trim, e, 0, 2.0, None, check, threading.Lock())["ok"], "a trim after the rollback conflicts with the file"
