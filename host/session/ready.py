"""When a session is ready to be driven (Session.open's wait): every leg's encoder read valid (STATUS: q and t finite; a leg the G474
does not know is NaN, host/machine/realmachine.py), the host's clock mapped (the first status ingested: Host.enc exists; host/clock/model.py) and the cranks at rest (firmware.REST: what
an enable asks for). The one place this is decided:
the bring-up console, the server's build and the scripts all wait here, not on a sleep.
"""

from __future__ import annotations

import math

import numpy as np

from host.link import wire
from host.link.fwcfg import const
from host.link.linkio import LinkError
from host.link.wiremsg import Status

REST = const("REST")  # rad/s of crank: at rest (the firmware's, fw_cfg.h)


def missing(st: Status, enc, lost: str | None) -> list[str]:
    """What is not ready yet (empty: ready). `enc`: the host's newest reading (Host.enc; None until a status arrives); `lost`: why the link is down."""
    out = []
    if lost is not None:
        out.append(f"the link ({lost})")
    bad = [i for i in range(wire.N) if not (math.isfinite(st.q[i]) and math.isfinite(st.t[i]))]
    if bad:
        out.append(f"legs {bad} (no valid encoder read: is the motor power on?)")
    if enc is None:
        out.append("the clock map (no status ingested by the host yet)")
    elif np.abs(enc.qd).max() > REST:
        out.append("the platform at rest (an enable would be refused: it is moving)")
    return out


def await_ready(s, timeout: float) -> None:
    """Until `s` is ready (see missing), polling link time; LinkError naming what is missing after `timeout` link s."""
    end = s.clock.now() + timeout
    while True:
        st = s.machine.status()
        with s.runner.lock:
            why = missing(st, s.host.enc, s.machine.lost)
        if not why:
            return
        if s.clock.now() >= end:
            raise LinkError(f"not ready after {timeout:g} s: missing " + "; ".join(why))
        s.clock.sleep(0.01)
