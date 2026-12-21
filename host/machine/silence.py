"""What the host's silence did to the machine, as the G474's last HEALTH says (#945, #953; firmware/g474/core/fw_cfg.h FW_USB_QUIET; the HEALTH quiet tail,
host/link/wirehealth.py).

A host that goes silent is held, not faulted and never released: past QUIET the machine stays `on`, every drive frozen where it stands (the measured pose, not the
last command), for as long as the silence lasts. The stream coming back does not end it: the G474 refuses TARGETs until the host asks for a
new motion (MOTION, SC3 #1199), and the motion under way is abandoned. `why` says so while it lasts, so an agent reads the state and the next step from the
status, not from the console."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from host.base.fwcfg import const
from host.link.wirehealth import HEALTH_PERIOD_S as HEALTH_PERIOD_S, HEALTH_STALE_FRAMES as HEALTH_STALE_FRAMES
from host.link.wirehealth import HEALTH_STALE_S as HEALTH_STALE_S

QUIET_S = const("USB_QUIET")  # s of host silence the G474 reports host_quiet at
# HEALTH's period and staleness bound: host/link/wirehealth.py (the link reads them too, below this layer).


@dataclass(frozen=True)
class HostSilence:
    quiet: bool  # a silence is live: the drives hold at the measured pose, nothing faulted, nothing released
    episodes: int  # silences begun since the G474 booted
    longest_s: float  # the longest, ended by the host's return
    why: str | None  # while the silence lasts: what the machine is doing and what ends it; None: none is live


def of(health: list) -> HostSilence | None:
    """The silence as the last HEALTH says (`health`: RtMachine.health(), (t, HealthMsg) pairs); None: no HEALTH yet, or a firmware without the tail."""
    if not health or health[-1][1].quiet is None:
        return None
    episodes, now, longest_ms = health[-1][1].quiet
    why = (
        "host silent: the drives hold at the measured pose (not released); the motion under way is abandoned, a new motion ends the hold"
        if now == 1
        else None
    )
    return HostSilence(now == 1, episodes, longest_ms / 1e3, why)


def current(health: list, now: float) -> tuple[float, Any] | None:
    """The last of `health` ((host s, HealthMsg) pairs, oldest first) when it arrived within HEALTH_STALE_S of `now`, on the same clock; None: no
    HEALTH, or a stale one. A NaN `now` is stale too: no comparison with it holds. The age must read in [0, HEALTH_STALE_S]: a stamp after `now`
    (no clock runs backwards, so only a broken one) is no answer either."""
    if not health or health[-1][0] is None:  # an untimed HEALTH (no telemetry offset yet) has no age: no answer
        return None
    age = now - health[-1][0]
    if not 0.0 <= age <= HEALTH_STALE_S:
        return None
    return health[-1]
