"""Round 18 #210: the caltrim worker's snapshot of the running zero and its write are ONE critical section under the runner's lock. An
operator's zero (which takes the same lock) between a snapshot and a write cannot be overwritten by the stale snapshot: it waits for the write,
and the write holds the snapshot the save began with."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import numpy as np

from host.cal import calib
from host.cal.calstore import CalStore, origin_of
from host.calrun import caltrim
from tests.calfixtures import cal_file as _cal_file_fixture
from tests.livestub import session_stub

cal_file = _cal_file_fixture


def test_an_operator_zero_during_the_save_waits_for_it_and_is_not_overwritten(cal_file, monkeypatch):
    R = threading.RLock()
    events: list[str] = []
    real_update = CalStore.update
    writing = threading.Event()

    def slow_update(self, actor, reason, fn, **kw):
        writing.set()
        time.sleep(0.4)  # the store's write, slow: the operator's zero comes meanwhile
        events.append("save written")
        return real_update(self, actor, reason, fn, **kw)

    monkeypatch.setattr(CalStore, "update", slow_update)
    snapshot = np.full(6, 0.1)
    host = SimpleNamespace(cal=snapshot.copy(), trim_frozen=False)
    psess = session_stub(host=host, calib=calib.load(cal_file), geom=None)
    psess.runner.lock = R  # the runner's lock the operator's zero takes too

    def operator():
        writing.wait(2)
        with R:  # the operator's zero: the runner's lock, as a trim or a re-zero takes it
            host.cal = np.full(6, 0.2)
            events.append("operator zero")

    th = threading.Thread(target=operator)
    th.start()
    caltrim.save_snapshot(psess, "trim", origin_of("trim", verb="calrun.trim"))
    th.join(5)
    assert events == ["save written", "operator zero"], f"the operator's zero was not ordered after the save: {events}"
    assert np.allclose(np.asarray(CalStore(cal_file).read()["zero"], float), snapshot), "the file does not hold the snapshot the save began with"
    assert np.allclose(np.asarray(host.cal, float), 0.2), "the operator's zero was overwritten"
