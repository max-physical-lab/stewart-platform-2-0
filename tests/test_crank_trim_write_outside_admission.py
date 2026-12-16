"""Round 10 B3, round 17 #203, #264: the crank trim's file write holds no admission lock. The Stop check runs before the write (#264) and again at the
publish (StopAdmission.commit): a Stop admitted between the trim's check and its publish voids the trim, which undoes its write exactly and is
refused with the Stop's reason (the rollback contract of #196, #207, #209, #212). A Stop admitted while the write is blocked is admitted at once
(its admission never waits on the disk)."""

from __future__ import annotations

import json
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from host.calrun import calwrites
from host.cal import calib
from tests.calfixtures import cal_file as _cal_file_fixture
from tests.livestub import stops_for
from tests.test_calwrites import Machine, engine, file_of, verb

cal_file = _cal_file_fixture
STOP = ("stop", "stop", True, {"type": "power", "action": "stop"}, frozenset())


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
    stops = stops_for(SimpleNamespace(vision=None, session=None))
    waited: list[float] = []

    def during_write():
        slow_save["hook"] = None  # (once: the trim's undo is a write too, and is not voided again)
        th = threading.Thread(target=lambda: _timed(stops, waited), daemon=True)
        th.start()
        th.join(2.0)

    slow_save["hook"] = during_write
    r = verb(calwrites.trim, e, 0, 2.0, None, stops, stops.epoch)
    assert not r["ok"] and "Stop" in r["msg"], (
        r
    )  # (the Stop came during the write: the trim is voided and its write undone, #264)
    assert waited, "the Stop's admission was never tried during the write"
    assert waited[0] < 0.05, f"the Stop's admission waited {waited[0]:.3f} s for the trim's file write"
    stops.give_token()


def _timed(stops, waited: list) -> None:
    t = time.monotonic()
    stops.admit(*STOP)
    waited.append(time.monotonic() - t)


def test_a_stop_admitted_during_the_write_voids_the_trim_and_undoes_its_write(tmp_path, cal_file, slow_save):
    """#264, the rollback contract: a Stop admitted during the trim's write voids the trim. The write is undone exactly once (one write and one
    undo: the file's zero is the pre-trim value bit for bit, in radians, #212), the memory zero is unchanged, the session's rev follows the file,
    and the reply says the Stop voided it. Once the Stop's token is given back, a trim succeeds with no conflict."""
    e = engine(tmp_path, Machine(), calib.load(cal_file))
    stops = stops_for(SimpleNamespace(vision=None, session=None))
    zero_file_before, zero_mem_before = file_of(cal_file)["zero"], e.zero_deg.copy()

    def stop_during_write():
        slow_save["hook"] = None  # (once: the undo's write must not be voided again)
        stops.admit(*STOP)  # a Stop is admitted while the file is being written

    slow_save["hook"] = stop_during_write
    r = verb(calwrites.trim, e, 0, 2.0, None, stops, stops.epoch)
    assert not r["ok"] and "Stop" in r["msg"], r
    assert slow_save["calls"] == 2, "the trim's write and its undo: exactly one of each"
    assert file_of(cal_file)["zero"] == zero_file_before, "the file's zero is not the pre-trim value bit for bit"
    assert np.array_equal(e.zero_deg, zero_mem_before), "the memory zero moved although the trim was voided"
    assert np.allclose(file_of(cal_file)["zero"], np.radians(e.zero_deg), atol=1e-9), (
        "the file (radians) and the memory (degrees) zero disagree"
    )
    assert e.s.calib.rev == file_of(cal_file)["rev"], "the session's calibration rev does not follow the file"
    stops.give_token()
    assert verb(calwrites.trim, e, 0, 2.0, None, stops, stops.epoch)["ok"], (
        "a trim after the Stop's token is given back conflicts with the file"
    )


def test_a_crank_trim_voided_by_a_stop_before_it_writes_refuses_with_no_write(tmp_path, cal_file, slow_save):
    """The trim's Stop check runs before anything is written: a Stop admitted since the command refuses the trim, and the file and
    the zero are as they were (no write at all)."""
    e = engine(tmp_path, Machine(), calib.load(cal_file))
    stops = stops_for(SimpleNamespace(vision=None, session=None))
    before_file, before_zero = cal_file.read_bytes(), e.zero_deg.copy()
    epoch = stops.epoch
    stops.admit(*STOP)  # the Stop came since the command

    r = verb(calwrites.trim, e, 0, 2.0, None, stops, epoch)
    assert not r["ok"] and "Stop" in r["msg"], r
    assert slow_save["calls"] == 0, "the trim wrote the file although a Stop had voided it before the write"
    assert cal_file.read_bytes() == before_file and np.array_equal(e.zero_deg, before_zero)


def test_a_caltrim_increment_voided_by_a_stop_changes_neither_memory_nor_file(cal_file):
    """caltrim.trim's check runs under the runner's lock before the zero changes: a voided increment moves nothing."""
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
    assert (before_mem is None and now_mem is None) or (
        before_mem is not None and now_mem is not None and np.array_equal(now_mem, before_mem)
    ), "a voided increment changed the running zero"
    assert json.loads(cal_file.read_text())["zero"] == before_file, "a voided increment reached the file"
