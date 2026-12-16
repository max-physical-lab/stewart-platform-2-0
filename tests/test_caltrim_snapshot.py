"""The caltrim worker's publish of the running zero (round 19 #217, optimistic publish). The store write may wait ~10 s for the file lock, so
it runs WITHOUT the runner's lock: the tick never waits on it. An operator's zero during the write is never overwritten: the publish is
checked under the lock against the running zero it was taken from, and written again if that changed."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from host.cal import calhist, calib
from host.cal.calstore import CalStore, origin_of
from host.calrun import caltrim
from tests.calfixtures import cal_file as _cal_file_fixture
from tests.livestub import session_stub

cal_file = _cal_file_fixture


def _slow_store(monkeypatch, seconds: float, events: list[str], writing: threading.Event):
    real_update = CalStore.update

    def slow_update(self, actor, reason, fn, **kw):
        writing.set()
        time.sleep(seconds)  # the store's write, slow: the operator's zero comes meanwhile
        events.append("save written")
        return real_update(self, actor, reason, fn, **kw)

    monkeypatch.setattr(CalStore, "update", slow_update)


@pytest.mark.timing
def test_a_store_lock_held_for_seconds_never_stalls_the_tick(cal_file):
    """The store's file lock held by another process for ~1.5 s: the tick (a thread taking the runner's lock every 5 ms) waits < 50 ms."""
    R = threading.RLock()
    host = SimpleNamespace(cal=np.full(6, 0.1), trim_frozen=False)
    psess = session_stub(host=host, calib=calib.load(cal_file), geom=None)
    psess.runner.lock = R
    lock_path = CalStore(cal_file).lock_path
    held = threading.Event()

    def holder():
        with calhist.flock(lock_path, 0, "test holder"):
            held.set()
            time.sleep(1.5)

    th = threading.Thread(target=holder)
    th.start()
    held.wait(2)
    worst = 0.0
    saver = threading.Thread(target=caltrim.save_snapshot, args=(psess, "trim", origin_of("trim", verb="calrun.trim")))
    saver.start()
    end = time.monotonic() + 1.4
    while time.monotonic() < end:
        t0 = time.monotonic()
        with R:
            pass
        worst = max(worst, time.monotonic() - t0)
        time.sleep(0.005)
    th.join(5)
    saver.join(15)
    assert worst < 0.05, f"the tick waited {worst * 1000:.0f} ms for the runner's lock while the store was busy"
    assert np.allclose(np.asarray(CalStore(cal_file).read()["zero"], float), 0.1), (
        "the publish did not land after the lock was freed"
    )


def test_an_operator_zero_during_the_write_is_not_overwritten(cal_file, monkeypatch):
    R = threading.RLock()
    events: list[str] = []
    writing = threading.Event()
    _slow_store(monkeypatch, 0.4, events, writing)
    host = SimpleNamespace(cal=np.full(6, 0.1), trim_frozen=False)
    psess = session_stub(host=host, calib=calib.load(cal_file), geom=None)
    psess.runner.lock = R

    def operator():
        writing.wait(2)
        with R:  # the operator's zero: the runner's lock, as a trim or a re-zero takes it
            host.cal = np.full(6, 0.2)
            events.append("operator zero")

    th = threading.Thread(target=operator)
    th.start()
    caltrim.save_snapshot(psess, "trim", origin_of("trim", verb="calrun.trim"))
    th.join(5)
    assert np.allclose(np.asarray(host.cal, float), 0.2), "the operator's zero was overwritten in memory"
    assert np.allclose(np.asarray(CalStore(cal_file).read()["zero"], float), 0.2), (
        "the file holds the stale snapshot, not the operator's zero"
    )
    assert events.count("save written") == 2, "the stale publish was not repeated with the newer zero"
