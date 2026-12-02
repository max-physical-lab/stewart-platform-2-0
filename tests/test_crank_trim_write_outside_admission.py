"""Round 10 B3: the crank trim's file write does not hold the admission lock. The check runs under the admission lock (a Stop admitted
since the command voids it), the store write runs outside it, and the check is repeated after the write: a Stop that came during the write
rolls the file's zero back and refuses the trim, with nothing moved in memory."""

from __future__ import annotations

import json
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
    real = calwrites.save_zero
    state = {"hook": None, "calls": 0}

    def slow(base, zero, reason, geom=None, origin=None):
        state["calls"] += 1
        if state["hook"] is not None:
            state["hook"]()
        time.sleep(0.75)  # a slow store write (a loaded disk: the fullsync median is 10-14 ms; this is the bad case)
        return real(base, zero, reason, geom, origin)

    monkeypatch.setattr(calwrites, "save_zero", slow)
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


def test_a_crank_trim_voided_by_a_stop_before_it_writes_refuses_with_no_write(tmp_path, cal_file, slow_save):
    """Survivor M10: calwrites.trim's check runs before anything is written: a Stop admitted since the command refuses the trim, and the file and
    the zero are as they were (no write at all)."""
    e = engine(tmp_path, Machine(), calib.load(cal_file))
    before_file, before_zero = cal_file.read_bytes(), e.zero_deg.copy()

    def check():
        raise ValueError("not run: a Stop came while it was certified")

    r = verb(calwrites.trim, e, 0, 2.0, None, check, threading.Lock())
    assert not r["ok"] and "Stop" in r["msg"], r
    assert slow_save["calls"] == 0, "the trim wrote the file although a Stop had voided it before the write"
    assert cal_file.read_bytes() == before_file and np.array_equal(e.zero_deg, before_zero)


def test_a_caltrim_increment_voided_by_a_stop_changes_neither_memory_nor_file(cal_file):
    """Survivor M14: caltrim.trim's check runs under the runner's lock before the zero changes: a voided increment moves nothing."""
    from host.calrun import caltrim
    from host.cal import calib as _calib
    from tests.test_caltrim import live_of, session

    s = session(_calib.load(cal_file))
    before_mem = None if s.host.cal is None else np.array(s.host.cal, float)
    before_file = json.loads(cal_file.read_text())["zero"]
    live = live_of(s)
    epoch = live.stops.admitted_epoch(None)  # the increment's command, admitted before the Stop
    live.stops.admit("stop", "stop", True, {"type": "power", "action": "stop"}, frozenset())  # a Stop came since
    live.stops.give_token()

    try:
        caltrim.trim(live, 2, 0.5, epoch=epoch)
    except ValueError:
        pass
    caltrim.flush()
    now_mem = None if s.host.cal is None else np.array(s.host.cal, float)
    assert (before_mem is None and now_mem is None) or (before_mem is not None and now_mem is not None and np.array_equal(now_mem, before_mem)), "a voided increment changed the running zero"
    assert json.loads(cal_file.read_text())["zero"] == before_file, "a voided increment reached the file"
