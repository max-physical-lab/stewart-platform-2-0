"""When a session is ready to be driven (Session.open's wait): every leg's encoder read valid (STATUS: q and t finite; a leg the G474
does not know is NaN, host/rtclient/machine.py), the host's clock mapped (the first status ingested: Host.enc exists; host/clock/model.py) and the cranks at rest (powerrules.REST: what
an enable asks for). The one place this is decided:
the bring-up console, the server's build and the scripts all wait here, not on a sleep.
"""

from __future__ import annotations

import math

from host.link import wire
from host.base.linkvocab import LinkError
from host.base.linkvocab import Status
from host.safety.powerview import EncoderReads, fastest_crank
from host.safety.powerrules import REST  # rad/s of crank: at rest (the firmware's, fw_cfg.h); its one definition


class NotReady(LinkError):
    """The G474 answered but the session is not ready within the wait (await_ready): `legs`, the legs with no valid encoder read (all six: the
    motor power is off, or no drive answers; some: those drives) and `link`, why the link is down (None: the G474 answers), so the frames can say
    which (host/machine/absent.py, host/safety/boardstate.py)."""

    def __init__(self, message: str, legs: list[int], link: str | None = None):
        super().__init__(message)
        self.legs, self.link = legs, link


def unread(st: Status) -> list[int]:
    """The legs whose encoder read is not valid (q or t not finite: a leg the G474 does not know is NaN)."""
    return [i for i in range(wire.N) if not (math.isfinite(st.q[i]) and math.isfinite(st.t[i]))]


def missing(st: Status, enc: EncoderReads | None, lost: str | None) -> list[str]:
    """What is not ready yet (empty: ready). `enc`: the host's newest reading (Host.enc; None until a status arrives); `lost`: why the link is down."""
    out: list[str] = []
    if lost is not None:
        out.append(f"the link ({lost})")
    if bad := unread(st):
        out.append(f"legs {bad} (no valid encoder read: is the motor power on?)")
    if enc is None:
        out.append("the clock map (no status ingested by the host yet)")
    elif (speed := fastest_crank(enc)) is not None and speed > REST:
        seen = "its speed is not known until every leg is read twice" if math.isinf(speed) else "it is moving"
        out.append(f"the platform at rest (an enable would be refused: {seen})")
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
            raise NotReady(f"not ready after {timeout:g} s: missing " + "; ".join(why), unread(st), s.machine.lost)
        s.clock.sleep(0.01)
