"""What the host's silence did to the machine, as the G474's last HEALTH says (#945, #953; firmware/g474/core/fw_cfg.h FW_USB_QUIET; the HEALTH quiet tail,
host/link/wirehealth.py).

A host that goes silent is held, not faulted and never released: past QUIET the machine stays `on`, every drive frozen where it stands (the measured pose, not the
last command), for as long as the silence lasts; the first TARGET back ends it. `why` says so while it lasts, so an agent reads the state and the next step from the
status, not from the console."""

from __future__ import annotations

from dataclasses import dataclass

from host.link.fwcfg import const

QUIET_S = const("USB_QUIET")  # s of host silence the G474 reports host_quiet at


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
