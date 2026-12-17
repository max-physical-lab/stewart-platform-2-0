"""The G474's clock model replays a real link to the bit: tests/data/clock_g474_slice.npz holds two slices of the REAL hub's raw logs
(felix ~/sp2-state/links, 2026-12-04; per STATUS: arrival link time, its `now`, its `off`, and the θ ClockSync (host/link clocksync, removed)
gave it before it became host/clock/model.py, from the slice's first STATUS).
- `rows`: the whole 72 s connection of link-20261204-093054 (11 390 STATUS; no host frame reached the G474: `off` NaN, θ = −up).
- `mid`: 12 000 STATUS of link-20261204-075934 from its 25 806th: 2000 before its first whose θ is NTP's midpoint (the host's frames
  reach the G474: its `off` is this hub's), then 10 000 of them. It is the newest raw log with any: in the 21 newer ones the G474's
  `off` is an earlier hub's (off + up beyond REBASE), so θ = −up there.
Six whole raw logs of that day (9 880 029 STATUS) gave the same θ at every STATUS, old against new, when it moved (12-04)."""

from pathlib import Path

import numpy as np
import pytest

from host.clock.model import ClockModel
from host.base.fwcfg import const

SLICE = Path(__file__).parent / "data" / "clock_g474_slice.npz"


@pytest.mark.parametrize(("key", "n", "midpoints"), [("rows", 11390, 0), ("mid", 12000, 10000)])
def test_the_g474_theta_is_the_old_clocksyncs_at_every_status_of_a_real_link(key, n, midpoints):
    rows = np.load(SLICE)[key]
    m = ClockModel(const("RISE"), const("PLAY_REBASE"))
    got, mids = [], 0
    for t, now, off, _ in rows:
        m.sample(float(t), float(now), float(off))
        got.append(m.theta)
        mids += bool(np.isfinite(m.off) and abs(m.off + m.up) <= m.rebase)
    assert len(rows) == n and np.isfinite(rows[:, 1]).all()
    assert mids == midpoints  # the STATUS whose θ is the midpoint
    assert np.array_equal(np.array(got), rows[:, 3], equal_nan=True)
