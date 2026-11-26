"""When a session is ready to be driven (Session.open's wait): every leg's encoder read valid (STATUS: q and t finite; a leg the G474
does not know is NaN, host/realmachine.py) and the host's clock mapped (the first status ingested: Host.enc exists; host/clocksync.py). The one place this is decided:
the bring-up console, the server's build and the scripts all wait here, not on a sleep.
"""

from __future__ import annotations

import math

from . import wire
from .linkio import LinkError
from .machine import Status


def missing(st: Status, mapped: bool, lost: str | None) -> list[str]:
    """What is not ready yet (empty: ready). `mapped`: the host has its first mapped read (Host.enc, set when a status arrives); `lost`: why the link is down."""
    out = []
    if lost is not None:
        out.append(f"the link ({lost})")
    bad = [i for i in range(wire.N) if not (math.isfinite(st.q[i]) and math.isfinite(st.t[i]))]
    if bad:
        out.append(f"legs {bad} (no valid encoder read)")
    if not mapped:
        out.append("the clock map (no status ingested by the host yet)")
    return out


def await_ready(s, timeout: float) -> None:
    """Until `s` is ready (see missing), polling link time; LinkError naming what is missing after `timeout` link s."""
    end = s.clock.now() + timeout
    while True:
        st = s.machine.status()
        with s.runner.lock:
            why = missing(st, s.host.enc is not None, getattr(s.machine, "lost", None))
        if not why:
            return
        if s.clock.now() >= end:
            raise LinkError(f"not ready after {timeout:g} s: missing " + "; ".join(why))
        s.clock.sleep(0.01)
