"""RealRunner.recent (host/served/realrun.py): the last n ticks' lateness from the same ring as jitter(), wrapped past KEEP."""

from typing import Any, cast

import numpy as np

from host.link.linkio import Clock
from host.served.realrun import KEEP, RealRunner


def test_recent_reads_the_last_n_ticks_of_the_ring():
    r = RealRunner(cast(Any, None), cast(Any, None), Clock())  # no host: recent() reads only the ring
    assert r.recent() == {"p99_ms": None, "max_ms": None, "overruns": 0}
    ticks = KEEP + 100  # wrapped: the newest 100 overwrote the ring's start
    late = np.arange(ticks) * 1e-6  # s: tick k was k µs late
    r.late[np.arange(ticks) % KEEP] = late
    r.ticks, r.overruns = ticks, 3
    got = r.recent(800)
    assert got["max_ms"] == late[-1] * 1e3 and got["overruns"] == 3
    assert np.isclose(got["p99_ms"], np.percentile(late[-800:], 99) * 1e3)
