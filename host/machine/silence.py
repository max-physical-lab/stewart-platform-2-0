"""What the host's silence did to the machine, as the G474's last HEALTH says (#945, #953; firmware/g474/core/fw_cfg.h FW_USB_QUIET; the HEALTH quiet tail,
host/link/wirehealth.py).

A host that goes silent is held, not faulted and never released: past QUIET the machine stays `on`, every drive frozen where it stands (the measured pose, not the
last command), for as long as the silence lasts; the first TARGET back ends it. `why` says so while it lasts, so an agent reads the state and the next step from the
status, not from the console."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from host.base.fwcfg import CORE, const

QUIET_S = const("USB_QUIET")  # s of host silence the G474 reports host_quiet at
# The G474 sends a HEALTH frame every FW_HEALTH_TICKS STATUS ticks (fw_app.h), each FW_TICK long (fw_cfg.h): 10 Hz on its own clock, which is link
# time (host/base/clock.py). A HEALTH older than HEALTH_STALE_FRAMES of those periods is no answer: the G474 has stopped reporting, so its silence
# and its ambiguous legs are not measured. HEALTH_STALE_FRAMES is named, not measured.
# HEALTH_STALE_S is in seconds of the host clock (host/base/clock.py), the clock a HEALTH's receipt is mapped onto (host/rtclient/machine.py
# `_on_health`, with the telemetry offset). On REAL that is the wall (Clock(1.0)); on SIM it is the emulator's world, so a SIM bound is
# HEALTH_STALE_S / scale wall seconds. A held link stands still, so a HEALTH's age does not grow while it is held. The bound measures how long
# the G474 has been silent, not how old the state it reports is.
HEALTH_PERIOD_S = const("HEALTH_TICKS", CORE / "fw_app.h") * const("TICK")
HEALTH_STALE_FRAMES = 3
HEALTH_STALE_S = HEALTH_STALE_FRAMES * HEALTH_PERIOD_S


@dataclass(frozen=True)
class HostSilence:
    quiet: bool  # a silence is live: the drives hold at the measured pose, nothing faulted, nothing released
    episodes: int  # silences begun since the G474 booted
    longest_s: float  # the longest, ended by the host's return
    why: str | None  # while the silence lasts: what the machine is doing and what ends it; None: none is live


def of(health: list) -> HostSilence | None:
    """The silence as the last HEALTH says (`health`: LinkCore.health(), (t, HealthMsg) pairs); None: no HEALTH yet, or a firmware without the tail."""
    if not health or health[-1][1].quiet is None:
        return None
    episodes, now, longest_ms = health[-1][1].quiet
    why = (
        "host silent: the drives hold at the measured pose (not released); the next TARGET from the host resumes"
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
