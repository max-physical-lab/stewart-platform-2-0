"""`fw settle`: the plate at rest with its pose written down, before a G474 reset we plan (a flash). Every reset cuts the drives' supply
(docs/hardware/controller-g474.md, reset start), so whatever still holds or still sags then sags unpowered and unseen: 2026-12-13 a flash 1.3 s after
`power release` found leg 1 8.2 deg from the reference (#938, >25 % of a turn: ambiguous). Settled first, the pose the reference holds is the pose the
drives wake at, and the whole turns resolve by continuity alone. The plate is not landed on blocks (the gearbox holds a released plate, backlash at home
<= 0.7 deg, #938): the caller moves it home first (tools/fw-flash.sh), where gravity's torque on the legs is low, and this releases it and waits for rest.
Never a gate: a flash that finds no live session goes on and says it did not settle.

    host.client --hub real fw settle [--wait S]   -> {settled, released, why, waited_s, before_deg, after_deg}  (crank degrees per leg)
"""

from __future__ import annotations

import math
import time

from host.base.linkvocab import LinkError
from host.link.linksup import IDLE_STATES

OFF_WAIT_S = 2.0  # s the release gets to show in STATUS before the rest is waited for (REAL 2026-12-13: flush saw `on` 0.01 s after release and gave up, #951)
SETTLE_WAIT_S = 12.0  # s the reads get to come to rest after the release (the 2.0's heaviest sag took > 1.3 s, #938)


def _deg(st) -> list[float]:
    return [round(math.degrees(x), 3) for x in st.q]


def _until_not_on(machine, wait_s: float) -> None:
    """STATUS still says `on` for a moment after the release went out, and Keeper.flush takes `on` for 'held where it is' and ends: wait for the drives to leave it."""
    end = time.monotonic() + wait_s
    while machine.status().state == "on" and time.monotonic() < end:
        time.sleep(0.01)


def settle(live, release, wait_s: float = SETTLE_WAIT_S) -> dict:
    """Release the drives that hold, wait for the reads to come to rest, write the rest to the last-pose file (Keeper.flush) and say what became of it.
    `release`: the one `power release` handler (host/session/powerverb.py), taken as an argument so this module stays free of the hub's imports."""
    s = live.session
    keeper = s.keeper
    out: dict = {"settled": False, "released": False, "why": None}
    try:
        st = s.machine.status()
        out["before_deg"] = _deg(st)
        if keeper is None:
            out["why"] = "no last-pose keeper in this session"
            return out
        if (
            st.state not in IDLE_STATES or "on" in st.drives
        ):  # (off, or booting with no drive on: nothing holds, and a release would be refused while the wait holds legs; a sag still in progress is waited for below)
            release()
            out["released"] = True
            _until_not_on(s.machine, OFF_WAIT_S)
        t0 = time.monotonic()
        rested = keeper.flush(wait_s)
        out["waited_s"] = round(time.monotonic() - t0, 2)
        out["after_deg"] = _deg(s.machine.status())
        out["settled"] = rested
        if not rested and any(math.isnan(x) for x in st.q):
            out["why"] = (
                "no encoder read yet (drives unpowered or booting): nothing holds the plate and no pose is known; the last-pose file keeps what it has"
            )
        elif not rested:
            out["why"] = (
                f"the reads were not at rest after {out['waited_s']} s (or the angles are not whole): the reference holds the last pose seen"
            )
    except (LinkError, ValueError) as e:
        out["why"] = f"{type(e).__name__}: {e}"
    return out
