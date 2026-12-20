"""A served emulated session after one re-zero, for the zeros-check tests (host/calrun/zerocheck.py)."""

from contextlib import ExitStack

import numpy as np

from host.calrun import rezero
from host.link.calmodel import TURN
from tests.calfixtures import seed_cal
from tests.emufix import crude_session, wait_booted


def rezero_once(tmp_path, monkeypatch):
    """(session, calibration path): booted, its calibration file seeded, and leg 0 re-zeroed by one whole turn (the zeros are unsafe and unverified)."""
    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    s = crude_session()
    with ExitStack() as cleanup:
        cleanup.callback(s.close)
        wait_booted(s)
        seed_cal(s.calib, path)
        q0 = s.machine.status().q.copy()
        rezero.rezero(s, q0 + np.array([1, 0, 0, 0, 0, 0]) * TURN, [0])
        cleanup.pop_all()
    return s, path
