"""Round 11 #136: a Stop freezes the trim on both rigs, and a trim a Stop froze is refused, not run. One check (StopAdmission.trim_check)
serves the platform's caltrim and the crank's calwrites; a new drive's install on the crank rig thaws the freeze (thaw_if_no_stop), the
same rule the platform keeps."""

from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from host.base.refused import Refused
from host.calrun import calwrites, caltrim
from tests.livestub import real_live


def _live():
    host = SimpleNamespace(mode=None, setpoint=np.zeros(6), trim_frozen=False, cal=None, trim=None)
    session = SimpleNamespace(runner=SimpleNamespace(lock=threading.RLock()), host=host, machine=None,
                              calib=SimpleNamespace(rev=7), geom=None)
    live = real_live(session, lambda m: None)
    live.session, live.vision = session, None
    return live, host


def _stop(live) -> None:
    live.stops.admit("stop-key", "stop", True, {"type": "power", "action": "stop"}, frozenset())
    live.stops.give_token()  # applied


def test_a_platform_trim_after_a_stop_is_refused_and_writes_nothing():
    live, host = _live()
    _stop(live)
    with pytest.raises(ValueError, match="froze the trim"):
        caltrim.trim(live, 0, 1.0, check=lambda: live.stops.trim_check(live.stops.epoch))
    assert host.cal is None, "a refused trim changed the zero"


def test_a_crank_trim_after_a_stop_is_refused_and_moves_nothing():
    live, host = _live()
    eng: Any = SimpleNamespace(lock=threading.RLock(), s=live.session, zero_deg=np.zeros(6), c_deg=np.full(6, 10.0), ramp_deg=None,
                          m=SimpleNamespace(status=lambda: SimpleNamespace(state="on"), calib=None), run_live=lambda: False,
                          log=lambda *a: None)
    _stop(live)
    with pytest.raises(Refused, match="froze the trim"):
        calwrites.trim(eng, 0, 1.0, check=lambda: live.stops.trim_check(live.stops.epoch), admission=live.stops.lock)
    assert eng.ramp_deg is None, "a crank trim ramped a leg the Stop held"
    assert np.allclose(eng.zero_deg, 0.0)




def test_a_stop_admitted_during_the_crank_trims_write_rolls_the_zero_back(tmp_path, monkeypatch):
    """Round 12 #147 (the second check, round 10 B3): a Stop admitted while the store write runs voids the trim after the write: the zero is
    rolled back, the trim refused, and no ramp moves the leg. Removing the second check lets the trim move the held leg."""
    from host.calrun import calwrites

    live, host = _live()
    live.session.calib = SimpleNamespace(rev=7)
    eng: Any = SimpleNamespace(lock=threading.RLock(), s=live.session, zero_deg=np.zeros(6), c_deg=np.full(6, 10.0), ramp_deg=None,
                               m=SimpleNamespace(status=lambda: SimpleNamespace(state="on"), calib=None), run_live=lambda: False,
                               log=lambda *a: None)
    written: list[str] = []

    def save_zero(base, zero, reason, geom=None, origin=None):
        written.append(reason)
        if reason.startswith("trim id") and "rolled back" not in reason:
            _stop(live)  # a Stop is admitted while the file is being written
        return base

    monkeypatch.setattr(calwrites, "_save_zero", save_zero)
    epoch = live.stops.epoch
    with pytest.raises(Refused, match="Stop"):
        calwrites.trim(eng, 0, 1.0, check=lambda: live.stops.trim_check(epoch), admission=live.stops.lock)
    assert any("rolled back" in w for w in written), "the zero was not rolled back"
    assert eng.ramp_deg is None, "a voided trim ramped the leg"
    assert np.allclose(eng.zero_deg, 0.0), "a voided trim changed the memory zero"
