"""The shared fixtures of the trim-freeze tests (tests/test_stop_trim_freeze.py, tests/test_stop_trim_freeze_writes.py): a host, a
RealLive's methods bound to a stub session, and the run helper. Split out so each test module stays under the file limit."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np

from host.session.host import Host
from tests.livestub import session_stub, snapshot_of, stops_for


def run(host, n, mode) -> list:
    """Ticks `host` in `mode` for n ticks, returning the sent angles (the same helper as test_host_trim, local so this file stands alone)."""
    from tests.test_host_trim import run as _run

    return _run(host, n, mode)


def drive_host(rig_json, cal0: float):
    """A host with a calibrated zero error to ramp toward, and its trim at zero (taken, not yet moved)."""
    from host.session.host import Follow

    h = Host(rig_json)
    h.cal = np.array([cal0, 0, 0, 0, 0, 0], float)
    h.trim = np.zeros(6)
    return h, Follow(lambda t: np.zeros(6))


def make_live(h, *, ready=None, epoch: int = 0):
    """A RealLive's methods bound to a stub session: the drive, the start and the hold read only these (round 7 P1, P2)."""
    from host.served import reallive

    def unready():
        raise RuntimeError("probe: not ready")

    s = session_stub(host=h, mode="idle", require_on=lambda *a, **k: None, ready=ready or unready)
    live = SimpleNamespace(
        session=s,
        vision=None,
        started_by=None,
        recording=None,
        trial=None,
        meter=None,
        trial_mark=None,
        hold_tap=None,
        session_rec=None,
        completed=0.0,
        _out=lambda m: None,
        check_stop=lambda e: None,
        admitted_epoch=lambda: epoch,
        lease=SimpleNamespace(holder=None),
        spec=SimpleNamespace(kind="emu"),
        trial_sig="none",
    )
    live.stops = stops_for(live)
    live.stops.epoch = epoch
    live.snapshot = snapshot_of(live)
    for name in ("drive", "start_trial", "hold", "hold_locked", "hold_after"):
        setattr(live, name, (lambda n: lambda *a, **k: getattr(reallive.RealLive, n)(live, *a, **k))(name))
    return live
