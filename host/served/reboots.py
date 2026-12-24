"""How often the host reboots a leg by itself while it waits for the drives (host/served/realreprobe.py), and when it names the leg to a person.

The G474 reports each leg whose drive answers and that has no crank angle (Status.back); the host answers with a reboot. A lost frame is no reason
for another: the boot asks again by itself (fw_cfg.h FW_MISSES, FW_REWRITES). Two things are:
    the reboot fell inside the drive's own power-up, whose end undoes what was written to it, FW_UP_HEARD after its first answer at the latest.
    The G474 waits that out after its own supply switch; of a drive whose connector or supply came and went it does not know. So the second try
    comes once the drive has been answering for STEADY since the first one's boot, which no power-up outlasts;
    what made the boot fail has ended. A drive that answers all the while shows that by nothing but a boot, and the machine takes control back with
    no person. So the host goes on for as long as the leg does not read, each time after twice the wait before, CAP at most.

After TRIES tries the power-up is ruled out, and the leg is handed over: the wait names it and says what a person can do (`words`) until it reads.
Its count and its waits start over only when it reads, when the G474 boots every leg (a supply switched on, a reset), or when a person asks
(`forget`: `power reboot`, Calibrate). Two events bring its next try forward, one try each: its drive went away and came back (a connector, a
supply), and another leg's boot ended while the G474 refused this one's (until then every Release is refused, fw_power.c power_release).

A G474 that does not report the drives (Status.back None) has no other sign of one than its answer to a reboot: nothing is counted.

Pure: each look's Status and the session's clock come in. Two threads use one object: the looks alone change a record, a person's command only drops
it whole."""

from __future__ import annotations

import math
from collections.abc import Collection
from dataclasses import dataclass

from host.base.fwcfg import const
from host.safety.supplywant import WINDOW_S

TRIES = 2
# s: the first wait. No power-up lasts longer after a drive's first answer.
STEADY = const("UP_HEARD")
# s between the first and the last of the looks in a row that did not find a drive reported, for it to have gone away: one such look is none, and
# one unanswered ping leaves a leg unreported 0.45 s at most (2 FW_PING_PERIOD + FW_NO_REPLY - FW_BACK_WINDOW), two 0.80 s at least
# (3 FW_PING_PERIOD - FW_BACK_WINDOW); a restarting drive is silent 0.79 s and its supply's gap.
GONE = const("PING_PERIOD") + const("NO_REPLY")
# s: the last wait, 72, the first doubling of STEADY that is WINDOW_S (60) or more, the time over which the host already judges whether its other
# recovery of the drives, switching their supply on again, only repeats itself. A doubled wait is about as long as the trouble has lasted, so a leg
# whose trouble is short waits about that long again, and any other CAP at most. One that never boots spends about a tenth of its time in a boot at
# the most: a boot takes 7.7 s at the longest (FW_MPWR_UP_S for the drive's first answer, FW_UP_HEARD and FW_UP_READY of its power-up, the misses).
# A boot reads the drive's settings back and writes its flash (0x9D) only where one differs (fw_boot.c).
CAP = STEADY * 2 ** math.ceil(math.log2(WINDOW_S / STEADY))


@dataclass
class _Leg:
    at: float = -math.inf  # the last try
    wait: float = 0.0  # from it to the next
    total: int = 0  # tries since it last read
    # its drive answers from here on, its last boot over; None: not reported since. Before its first boot: as if for ever, the first try waits for nothing
    heard: float | None = -math.inf
    away: float | None = None  # the first of the looks in a row that did not find it reported
    again: bool = False  # the next try waits for its drive only (the head's two events)
    handed: bool = False
    refused: str | None = None  # the G474's words, when it did not take the last try

    def look(self, back: bool, now: float) -> None:
        if back:
            self.away = None
            self.heard = now if self.heard is None else self.heard
            return
        self.away = now if self.away is None else self.away
        if self.heard is not None and now - self.away > GONE:
            # (a drive that goes away sooner after a boot than a power-up lasts may restart at every one: that is no news, its waits go on growing)
            self.again = self.again or self.away - self.heard >= STEADY
            self.heard = None

    def _steady(self, now: float) -> bool:
        return self.heard is not None and now - self.heard >= STEADY

    def due(self, now: float) -> bool:
        return self._steady(now) and (self.again or now - self.at >= self.wait)

    def spent(self, now: float) -> bool:
        """TRIES tries have had their time and did not bring it back, and none is due for a new reason."""
        return self.total >= TRIES and not self.again and self._steady(now) and now - self.at >= STEADY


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
            r.again = r.again or r.refused is not None

    def due(self, leg: int, now: float) -> bool:
        """Whether a leg reported back is to be rebooted now."""
        r = self._legs.get(leg)
        return r is None or r.due(now)

    def tried(self, leg: int, now: float, refused: str | None = None) -> None:
        """A reboot of the leg was sent and answered; `refused`: the G474 did not take it, or the release it needs first (the drive was asked
        nothing: it is as it was)."""
        r = self._legs.setdefault(leg, _Leg())
        r.at, r.wait, r.total = now, min(CAP, 2 * r.wait) or STEADY, r.total + 1
        r.again, r.refused = False, refused
        if refused is None:
            r.heard = None

    def forget(self, leg: int | None = None) -> None:
        """Nothing is held against the leg (None: any leg) any more."""
        if leg is None:
            self._legs.clear()
        else:
            self._legs.pop(leg, None)

    def refusals(self) -> dict[int, str]:
        """The legs whose last try the G474 did not take -> `leg N: ` its words."""
        return {leg: f"leg {leg}: {r.refused}" for leg, r in sorted(self._legs.items()) if r.refused is not None}

    def handed(self) -> set[int]:
        return {leg for leg, r in list(self._legs.items()) if r.handed}

    def words(self) -> dict[int, str]:
        """The legs handed over -> `leg N: ` what happened and what a person can do."""
        return {leg: _words(leg, r) for leg, r in sorted(self._legs.items()) if r.handed}


def _words(leg: int, r: _Leg) -> str:
    said = f" (the G474: {r.refused})" if r.refused else ""
    return (
        f"leg {leg}: no crank angle after {r.total} tries to boot it{said}; the host goes on trying while its drive answers, the next time within "
        f"{math.ceil(r.wait)} s of the last. Check the drive and its cable (power reboot tries it at once); if it still does not boot, switch the "
        "motor supply off and on (power motor off, power motor on)"
    )
