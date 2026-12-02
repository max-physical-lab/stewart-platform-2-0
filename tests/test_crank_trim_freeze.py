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
from host.session import scriptverb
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


def test_a_crank_drive_install_thaws_the_trim_so_a_trim_is_accepted_again(monkeypatch):
    live, host = _live()
    live.crank = SimpleNamespace(lock=threading.RLock(), note=None)
    _stop(live)
    assert host.trim_frozen
    monkeypatch.setattr(scriptverb.rigverbs, "script", lambda eng, msg: "started")
    scriptverb.script(live, 1, {"name": "excite"})  # a new drive's install (under the crank's lock, after the epoch check)
    assert host.trim_frozen is False, "a crank drive's install did not thaw the trim"
    live.stops.trim_check(live.stops.epoch)  # no longer refused
