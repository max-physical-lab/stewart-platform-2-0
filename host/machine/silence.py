"""What the host's silence did to the machine, as the G474's last HEALTH says (#945; firmware/g474/core/fw_cfg.h FW_USB_QUIET, FW_USB_RELEASE; the HEALTH quiet tail,
host/link/wirehealth.py).

A host that goes silent is held, not faulted: past QUIET the machine stays `on` and holds (`quiet`, live while the episode lasts); past RELEASE the G474 lets the
drives go by itself and is `off` (`why`, until the next Enable). Without `why` an `on` → `off` with no fault text is an unexplained state; with it, an agent reads the
cause and the next step from the status, not from the console."""

from __future__ import annotations

from dataclasses import dataclass

from host.link.fwcfg import const

QUIET_S = const("USB_QUIET")  # s of host silence the G474 reports host_quiet at
RELEASE_S = const("USB_RELEASE")  # s of it, T_release, the G474 releases the drives at (derived in fw_cfg.h from the longest host stall measured)


@dataclass(frozen=True)
class HostSilence:
    quiet: bool  # a silence is live: the targets are held, nothing faulted
    episodes: int  # silences begun since the G474 booted
    released: int  # of them ended by the release
    longest_s: float  # the longest, ended by the host's return or by the release
    why: str | None  # the machine is off because the silence released it (until the next Enable): the cause and the next step


def of(health: list) -> HostSilence | None:
    """The silence as the last HEALTH says (`health`: LinkCore.health(), (t, HealthMsg) pairs); None: no HEALTH yet, or a firmware without the tail."""
    if not health or health[-1][1].quiet is None:
        return None
    episodes, released, now, longest_ms = health[-1][1].quiet
    why = None
    if now == 2:
        why = f"released: host silent {longest_ms / 1e3:.1f} s (limit T_release {RELEASE_S:.2f} s): Enable to resume"
    return HostSilence(now == 1, episodes, released, longest_ms / 1e3, why)
