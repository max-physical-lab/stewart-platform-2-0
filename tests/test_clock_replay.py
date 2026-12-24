"""The G474's clock model replays a real link to the bit: tests/data/clock_g474_slice.npz holds two slices of the REAL hub's raw logs
(felix records links/link-20261204-*.jsonl.raw.*, read through core.storage: retention moved them to the offload disk; per STATUS: arrival
link time, its `now`, its `off`, and the θ ClockSync (host/link clocksync, removed) gave it before it became host/clock/model.py, from the
slice's first STATUS). Each slice is one pass over its link: every STATUS once, in arrival order.
- `rows`: the whole connection of link-20261204-093054: 5 695 STATUS (the hub's own count when it closed) over 7.41 s of arrivals, from
  the connect at link time 9.80 s to the write timeout that lost the link; no host frame reached the G474: `off` NaN, θ = −up.
- `mid`: 12 000 STATUS (27.85 s of arrivals) of link-20261204-075934 from its 25 806th: 2000 before its first whose θ is NTP's midpoint
  (the host's frames reach the G474: its `off` is this hub's), then 10 000 of them. It is the newest raw log with any: in the 21 newer
  ones the G474's `off` is an earlier hub's (off + up beyond REBASE), so θ = −up there.
Over six raw logs of that day as kept (093054, 065910, 072319, 083508, 090634, 093509: 4 018 329 STATUS, each segment read once, arrival
never back) ClockModel gives ClockSync's θ at every STATUS."""

from pathlib import Path

import numpy as np
import pytest

from host.clock.model import ClockModel
from host.base.fwcfg import const

SLICE = Path(__file__).parent / "data" / "clock_g474_slice.npz"


@pytest.mark.parametrize(("key", "span"), [("rows", 7.411), ("mid", 27.848)])
def test_each_slice_is_one_pass_over_its_link_every_status_once_in_arrival_order(key, span):
    rows = np.load(SLICE)[key]
    t, now = rows[:, 0], rows[:, 1]
    back = np.flatnonzero(np.diff(t) < 0)  # (STATUS of one USB read share its arrival: ties are in order)
    assert back.size == 0, f"arrival goes back after rows {back[:5]}"
    again = np.flatnonzero(np.diff(now) <= 0)  # a stretch read twice takes the G474's time back at the seam
    assert again.size == 0, f"the G474's time does not advance after rows {again[:5]}"
    assert t[-1] - t[0] == pytest.approx(span, abs=1e-3)  # s of arrivals the docstring says the slice covers


@pytest.mark.parametrize(("key", "n", "midpoints"), [("rows", 5695, 0), ("mid", 12000, 10000)])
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
