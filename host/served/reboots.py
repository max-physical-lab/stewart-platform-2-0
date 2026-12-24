"""How often the host reboots a leg by itself while it waits for the drives (host/served/realreprobe.py), and when it leaves the leg to a person.

The G474 reports each leg whose drive answers and that has no crank angle (Status.back); the host answers with a reboot. A lost frame is no reason
for another: the boot asks again by itself (fw_cfg.h FW_MISSES, FW_REWRITES). One thing is: the reboot fell inside the drive's own power-up, whose
end undoes what was written to it, FW_UP_HEARD after its first answer at the latest. The G474 waits that out after its own supply switch; of a
drive whose connector or supply came and went it does not know. So a leg has TRIES = 2:
    the first at the look that finds it back,
    the second once it has been reported back for STEADY without a break, which no power-up outlasts.
A third would ask the same drive in the same state the same thing, and a boot may write the drive's flash (0x9D).

A leg out of tries is handed over (`words`: the wait says them until the leg reads) and watched. It has its tries again when its drive may be in
another state: the drive went away and answers again (`GONE`), the G474 boots every leg (a supply switched on, a reset), or a person asks
(`forget`: `power reboot`, Calibrate). A drive that comes and goes is so booted at each return, and stays handed over until it reads. A leg whose
tries the G474 refused has them again too once another leg's boot ends: until then every Release is refused (fw_power.c power_release).

A G474 that does not report the drives (Status.back None) has no other sign of one than its answer to a reboot: nothing is counted.

Pure: each look's Status and the session's clock come in. Two threads use one object: the looks alone change a record, a person's command only drops
it whole."""

from __future__ import annotations

import math
from collections.abc import Collection
from dataclasses import dataclass

from host.base.fwcfg import const

TRIES = 2
STEADY = const("UP_HEARD")
# s unreported that say the drive went away. One unanswered ping leaves a leg unreported 0.45 s at most (2 FW_PING_PERIOD + FW_NO_REPLY -
# FW_BACK_WINDOW), two 0.80 s at least (3 FW_PING_PERIOD - FW_BACK_WINDOW); a restarting drive is silent 0.79 s and its supply's gap.
GONE = const("PING_PERIOD") + const("NO_REPLY")
# s after a reboot by which its boot has ended, answered or not: a power-up waited out again, then the misses. The G474 reports no leg it boots.
BOOT = const("MPWR_UP_S") + const("MISSES") * const("NO_REPLY")


@dataclass
class _Leg:
    tries: int = 0  # since a reboot could last end differently (the head says when)
    total: int = 0  # since it last read
    since: float | None = None  # reported back without a break from here
    seen: float = -math.inf  # last reported back, or the end of the boot it was sent
    handed: bool = False
    refused: str | None = None  # the G474's words, when it did not take the last try

    def look(self, back: bool, now: float) -> None:
        if back:
            self.seen = now
            self.since = now if self.since is None else self.since
            return
        self.since = None
        if now - self.seen > GONE:
            self.tries = 0

    def steady(self, now: float) -> bool:
        return self.since is not None and now - self.since >= STEADY

    def spent(self, now: float) -> bool:
        """Its tries did not bring it back: the last one has had its time, or its drive went away meanwhile."""
        return self.total >= TRIES and (self.tries == 0 or self.steady(now))


class Reboots:
    def __init__(self) -> None:
        self._legs: dict[int, _Leg] = {}
        self._booted: set[int] = set()  # the legs whose boot had ended at the last look

    def see(self, st, named: Collection[int], now: float) -> dict[int, str]:
        """A look's Status, before anything is sent for it -> the legs it hands over (`words`). `named`: the legs the G474 names ambiguous (their
        boot ended, their whole turn is the camera's: host/served/realturn.py)."""
        if st.back is None or st.state == "booting":
            self.forget()
        if st.state not in ("off", "fault"):
            return {}
        booted = {leg for leg, q in enumerate(st.q) if math.isfinite(q)} | set(named)
        if booted - self._booted:
            self._unblock()
        self._booted = booted
        over = {}
        for leg, r in list(self._legs.items()):
            if leg in booted:
                self.forget(leg)
                continue
            r.look(leg in st.back, now)
            if r.spent(now) and not r.handed:
                r.handed = True
                over[leg] = _words(leg, r)
        return over

    def _unblock(self) -> None:
        for r in list(self._legs.values()):
            if r.refused:
                r.tries = 0
                r.total = r.total if r.handed else 0

    def due(self, leg: int, now: float) -> bool:
        """Whether a leg reported back is to be rebooted now."""
        r = self._legs.get(leg)
        return r is None or r.tries == 0 or (r.tries < TRIES and r.steady(now))

    def tried(self, leg: int, now: float, refused: str | None = None) -> None:
        """A reboot of the leg was sent and answered; `refused`: the G474 did not take it, or the release it needs first."""
        r = self._legs.setdefault(leg, _Leg())
        r.tries, r.total = r.tries + 1, r.total + 1
        r.since, r.seen, r.refused = None, now + BOOT, refused

    def forget(self, leg: int | None = None) -> None:
        """The leg (None: every leg) has its tries again."""
        if leg is None:
            self._legs.clear()
        else:
            self._legs.pop(leg, None)

    def words(self) -> dict[int, str]:
        """The legs handed over -> `leg N: ` what happened and what a person can do."""
        return {leg: _words(leg, r) for leg, r in sorted(self._legs.items()) if r.handed}


def _words(leg: int, r: _Leg) -> str:
    said, again = (f" (the G474: {r.refused})", " or another leg's boot ends") if r.refused else ("", "")
    return (
        f"leg {leg}: no crank angle after {r.total} tries to boot it{said}; the host tries again only when its drive restarts{again}. "
        "Check the drive and its cable, then switch the motor supply off and on (power motor off, power motor on)"
    )
