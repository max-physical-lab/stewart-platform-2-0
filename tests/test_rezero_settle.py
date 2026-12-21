"""The first fresh read after ORIGIN (host/calrun/rezero.py read_after), on the emulated G474 (tests/emufix.py crude_session): a
plant still sagging after the relabel must not spend a round."""

import math
import threading
from dataclasses import replace

import numpy as np

from host.cal import calib as C
from host.calrun import rezero
from host.cal.calstore import CalStore
from host.calrun.rezero import TURN
from tests.emufix import crude_session, wait_booted


def test_a_sagging_first_fresh_read_after_origin_still_commits_in_one_round(tmp_path, monkeypatch):
    """#1687: the plant's sag after ORIGIN is still in flight at the first fresh STATUS (2° off, decaying): the read-back that
    judges the round waits for settled samples instead of missing TOLERANCE on the sagging one, so a bootstrapped file commits
    at rev 2 in one round, not rev 3 in two. The sag is injected on this thread's reads only (the runner reads the plant as it
    is), decaying on the session clock as a servo transient would."""
    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    s = crude_session()
    try:
        wait_booted(s)
        assert not path.exists()
        real_status, real_origin = s.machine.status, s.machine.origin
        main = threading.get_ident()
        sag: dict[str, float | None] = {"t0": None}  # (set at ORIGIN)

        def status():
            st, t0 = real_status(), sag["t0"]
            if t0 is None or threading.get_ident() != main:
                return st
            q = st.q.copy()
            q[1] += math.radians(2.0) * math.exp(-(s.clock.now() - t0) / 0.15)
            return replace(st, q=q)

        def origin(turns, origin=None):
            sag["t0"] = s.clock.now()
            return real_origin(turns, origin=origin)

        monkeypatch.setattr(s.machine, "status", status)
        monkeypatch.setattr(s.machine, "origin", origin)
        before = s.machine.status().q.copy()
        rezero.rezero(s, before + np.array([0, 1, 0, 0, 0, 0]) * TURN, [1])
        assert C.load(path).rev == 2 and CalStore(path).rev() == 2  # (one round: begin, commit)
    finally:
        s.close()
