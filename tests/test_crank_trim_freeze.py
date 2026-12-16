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
from host.calrun import calwrites, caltrim, trimsettle
from tests.livestub import real_live, session_stub


def _live():
    host = SimpleNamespace(mode=None, setpoint=np.zeros(6), trim_frozen=False, cal=None, trim=None)
    session = session_stub(host=host, machine=None, calib=SimpleNamespace(rev=7, zero=np.zeros(6)), geom=None, log=None)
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
        caltrim.trim(live, 0, 1.0, epoch=live.stops.epoch)
    assert host.cal is None, "a refused trim changed the zero"


def test_a_crank_trim_after_a_stop_is_refused_and_moves_nothing():
    live, host = _live()
    eng: Any = SimpleNamespace(
        lock=threading.RLock(),
        s=live.session,
        zero_deg=np.zeros(6),
        c_deg=np.full(6, 10.0),
        ramp_deg=None,
        m=SimpleNamespace(status=lambda: SimpleNamespace(state="on"), calib=None),
        run_live=lambda: False,
        log=lambda *a: None,
    )
    _stop(live)
    with pytest.raises(Refused, match="froze the trim"):
        calwrites.trim(eng, 0, 1.0, stops=live.stops, epoch=live.stops.epoch)
    assert eng.ramp_deg is None, "a crank trim ramped a leg the Stop held"
    assert np.allclose(eng.zero_deg, 0.0)


def test_a_stop_admitted_during_the_crank_trims_write_voids_the_trim_and_the_stop_settles_the_running_ramp(
    tmp_path, monkeypatch
):
    """#264, the rollback contract (as #196, #207, #209, #212): a Stop admitted while the store write runs voids the trim. Its write is undone
    once (one write, one undo), no new ramp starts, and the memory zero stays. The running ramp (a trim held before this one) is the Stop's to
    settle: the Stop's settlement writes its applied zero and leaves memory and file consistent."""
    from host.calrun import calwrites

    live, host = _live()
    live.session.calib = SimpleNamespace(rev=7, zero=np.zeros(6))
    eng: Any = SimpleNamespace(
        lock=threading.RLock(),
        s=live.session,
        zero_deg=np.zeros(6),
        c_deg=np.full(6, 10.0),
        ramp_deg=None,
        m=SimpleNamespace(status=lambda: SimpleNamespace(state="on"), calib=None),
        run_live=lambda: False,
        log=lambda *a: None,
    )
    ramp = {
        "c0_deg": eng.c_deg.copy(),
        "dq_deg": np.zeros(6),
        "T": 1.0,
        "t0": None,
        "legs": [],
        "th_deg": None,
        "trim": True,
        "theta_deg": eng.c_deg + 0.5,
    }
    eng.ramp_deg = ramp  # a trim ramp under way before this command
    written: list[str] = []

    def save_zero(base, zero, reason, geom=None, origin=None):
        written.append(reason)
        if reason.startswith("trim id"):
            _stop(live)  # a Stop is admitted while the file is being written
        return SimpleNamespace(zero_error=np.zeros(6), rev=8)

    monkeypatch.setattr(calwrites, "save_zero", save_zero)
    with pytest.raises(Refused, match="Stop"):
        calwrites.trim(eng, 0, 1.0, stops=live.stops, epoch=live.stops.epoch)
    assert len(written) == 2 and written[0] == "trim id1 +1" and written[1].startswith("trim rolled back"), (
        f"one write and one undo expected: {written}"
    )
    assert eng.ramp_deg is ramp, "a voided trim started or dropped a ramp"
    assert np.allclose(eng.zero_deg, 0.0), "the memory zero moved although the trim was voided"
    pend = trimsettle.settle_trim(eng)  # staged under the lock (#254), written by save() after it is released
    assert pend is not None, "the Stop did not find the running ramp"
    pend.save()
    assert written[-1].startswith("stop: trim settled"), written
    assert np.allclose(eng.zero_deg, 0.5), "the Stop did not settle the running ramp's zero"
