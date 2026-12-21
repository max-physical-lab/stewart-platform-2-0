"""A Stop freezes platform trim and a refused trim leaves the zero alone."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from host.calrun import caltrim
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
    # the daemon's freeze, mirrored into the host from its telemetry (a power Stop freezes its TrimState)
    live.session.host.trim_frozen = True


def test_a_platform_trim_after_a_stop_is_refused_and_writes_nothing():
    live, host = _live()
    _stop(live)
    with pytest.raises(ValueError, match="froze the trim"):
        caltrim.trim(live, 0, 1.0, epoch=live.stops.epoch)
    assert host.cal is None, "a refused trim changed the zero"
