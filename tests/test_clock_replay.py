"""The G474's clock model replays a real link to the bit: tests/data/clock_g474_slice.npz holds the 11 390 STATUS of the REAL hub's
start at 2026-12-04 09:30:54, the whole 72 s connection (felix ~/sp2-state/links/link-20261204-093054.jsonl raw log: arrival link time, its `now`, its `off`) and
the θ host/link/clocksync.py ClockSync gave each before it became host/clock/model.py. Six raw logs of that day (9 880 029 STATUS)
gave the same θ at every STATUS, old against new, when it moved (12-04)."""

from pathlib import Path

import numpy as np

from host.clock.model import ClockModel
from host.link.fwcfg import const

SLICE = Path(__file__).parent / "data" / "clock_g474_slice.npz"


def test_the_g474_theta_is_the_old_clocksyncs_at_every_status_of_a_real_link():
    rows = np.load(SLICE)["rows"]
    m = ClockModel(const("RISE"), const("PLAY_REBASE"))
    got = []
    for t, now, off, _ in rows:
        m.sample(float(t), float(now), float(off))
        got.append(m.theta)
    assert len(rows) == 11390 and np.isfinite(rows[:, 1]).all()
    assert np.array_equal(np.array(got), rows[:, 3], equal_nan=True)
