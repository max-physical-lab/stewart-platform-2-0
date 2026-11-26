"""When a session is ready to be driven (Session.open's wait): every leg's encoder read valid (STATUS: q and t finite; a leg the G474
does not know is NaN, host/realmachine.py) and the host's clock fitted at least once (host/clocksync.py: θ is taken from `off`;
before any status with `off`, θ is the uplink's own, not a fit). The one place this is decided:
the bring-up console, the server's build and the scripts all wait here, not on a sleep.
"""

from __future__ import annotations

import math

from . import wire
from .linkio import LinkError
from .machine import Status


def missing(st: Status, sync_now: float, lost: str | None) -> list[str]:
    """What is not ready yet (empty: ready). `sync_now`: the `now` the clock fit was last taken from (-inf: never); `lost`: why the link is down."""
    out = []
    if lost is not None:
        out.append(f"the link ({lost})")
    bad = [i for i in range(wire.N) if not (math.isfinite(st.q[i]) and math.isfinite(st.t[i]))]
    if bad:
        out.append(f"legs {bad} (no valid encoder read)")
    if math.isnan(st.off) or not math.isfinite(sync_now):  # (a fit taken from some status with `off`; the tick may lag the newest status)
        out.append("the clock fit (no G474 offset of the host's frames yet)")
    return out


def await_ready(s, timeout: float) -> None:
    """Until `s` is ready (see missing), polling link time; LinkError naming what is missing after `timeout` link s."""
    end = s.clock.now() + timeout
    while True:
        st = s.machine.status()
        with s.runner.lock:
            why = missing(st, s.host.sync.now, getattr(s.machine, "lost", None))
        if not why:
            return
        if s.clock.now() >= end:
            raise LinkError(f"not ready after {timeout:g} s: missing " + "; ".join(why))
        s.clock.sleep(0.01)
