"""#210: the caltrim worker's store write must not land a snapshot taken before a zero.apply's file write. The zero.apply writes the file, then
publishes its zero to host.cal under the runner's lock. A trim save whose snapshot predates the zero.apply's file write used to overwrite that
zero with its stale snapshot, and its compare-and-publish (which only checks host.cal) passed while the zero.apply's publish had not run yet:
the file kept the stale zero while host.cal held the operator's. The store write is now conditional on the snapshot's rev."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import numpy as np

from host.cal import calhist, calib
from host.cal.calstore import CalStore, origin_of
from host.calrun import caltrim
from tests.calfixtures import cal_file as _cal_file_fixture
from tests.livestub import session_stub

cal_file = _cal_file_fixture


def test_a_zero_written_after_the_snapshot_is_not_overwritten_by_it(cal_file, monkeypatch):
    R = threading.RLock()
    host = SimpleNamespace(cal=np.full(6, 0.1), trim_frozen=False)
    psess = session_stub(host=host, calib=calib.load(cal_file), geom=None)
    psess.runner.lock = R
    operator = np.full(6, 0.2)
    real = caltrim.update_with_retry
    first = []

    def operator_then_trim(path, geom, put, reason, origin, rev, live=None, source=None):
        if (
            not first
        ):  # the operator's zero.apply: its file write lands after the snapshot, its publish (under the lock) later
            first.append(1)
            doc = CalStore(path).update("host:trim", "operator zero", calib.trim_put(operator, calhist.now()))

            def publish():
                time.sleep(0.5)
                with R:
                    host.cal = operator.copy()
                    psess.calib = calib.adopt(psess.calib, doc, operator)

            publisher = threading.Thread(target=publish)
            publisher.start()
            first.append(publisher)
        return real(path, geom, put, reason, origin, rev, live, source)

    monkeypatch.setattr(caltrim, "update_with_retry", operator_then_trim)
    caltrim.save_snapshot(psess, "trim", origin_of("trim", verb="calrun.trim"))
    first[1].join(5)
    assert np.allclose(np.asarray(host.cal, float), 0.2), "the operator's zero was not published"
    assert np.allclose(np.asarray(CalStore(cal_file).read()["zero"], float), 0.2), (
        "the stale snapshot overwrote the operator's zero in the file"
    )
