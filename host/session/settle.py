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

from host.link.linkio import LinkError

SETTLE_WAIT_S = 12.0  # s the reads get to come to rest after the release (the 2.0's heaviest sag took > 1.3 s, #938)


def _deg(st) -> list[float]:
    return [round(math.degrees(x), 3) for x in st.q]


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
        if st.state != "off":  # (off: the drives hold nothing already; a sag still in progress is waited for below)
            release()
            out["released"] = True
        t0 = time.monotonic()
        rested = keeper.flush(wait_s)
        out["waited_s"] = round(time.monotonic() - t0, 2)
        out["after_deg"] = _deg(s.machine.status())
        out["settled"] = rested
        if not rested:
            out["why"] = f"the reads were not at rest after {out['waited_s']} s (or the angles are not whole): the reference holds the last pose seen"
    except (LinkError, ValueError) as e:
        out["why"] = f"{type(e).__name__}: {e}"
    return out
