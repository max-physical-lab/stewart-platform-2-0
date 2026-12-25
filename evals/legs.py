"""Whether the legs of the real machine still stand where their motors say, asked before and after each run of a ball test (evals/balltests.py).

A leg that comes loose turns against its motor. Its encoder is on the motor and cannot see that, and the hub stops for it only from 11.25 deg on
(host/calrun/slipguard.py): until then the plate is not where the law takes it to be, and a run says nothing of the law. The plate's camera sees it.
A still of the plate at rest (`cal vision-measure`, which turns no motor) says how far each crank is from its motor's reading.

Every still is kept with the run it belongs to, and one that cannot tell says so (`judged`). A round ends at a leg LOOSE_DEG off, and at one that slid
SLID_DEG since the round began: 12-25, leg index 2 slid on with each run, 1 deg by the eighth and 7 by the fourteenth, and nothing said so. Less is a
record."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from typing import Any

import aiohttp
import numpy as np

from core import paths
from host.base.refused import Refused
from host.cal.visionlimits import BOX_HI, BOX_LO, TRUST_PX
from host.calrun import slipguard, zerocheck
from host.client.api import Client

# deg of crank: such a leg has come loose, or lost its zero. The gross fault an alarm is for, over one tooth of its belt (4.5, host/rules/zeros.py
# TOOTH_CRANK_DEG).
LOOSE_DEG = 5.0
# deg of crank a leg may turn on its motor in one round. Between two stills of one round with the plate in the same place, sound legs read 0.6 apart at
# the most (1972 pairs of REAL's, 12-14 to 12-25; 0.3 in 99 of 100). With the plate farther apart than SAME_POSE that was up to 3.1: such a pair says nothing.
SLID_DEG = 1.0
SAME_POSE = 0.2  # of the calibration box's half width: 8 mm, 3 deg of tilt
WAIT_S = 20.0  # s: a still takes 0.6 to 4, its judging 2, and the hub's own zero check may have the camera first
POLL_S = 0.1  # s from one question whether it is done to the next

Ask = Callable[[dict[str, Any]], Any]  # a message to the hub -> its answer (host/client/api.py Client.ask)
# {judged: whether it says anything of the legs; why: it does not (else None); off_deg: each crank less its motor's reading, plate: the pose, or None}
Look = dict[str, Any]


def look(hub: str) -> Look:
    """One still now, of a plate at rest."""
    try:
        # (not by `host.client`: a process for each question made it 38 s on a busy Mac)
        with Client(paths.url(hub), who="the ball ladder, looking at the legs") as c:
            return read(still(c.ask))
    except (Refused, RuntimeError, OSError, aiohttp.ClientError) as e:
        return {"judged": False, "why": str(e) or type(e).__name__, "off_deg": None, "plate": None}


def still(ask: Ask) -> dict[str, Any]:
    """The row of a still taken now (host/camera/visioncal.py `one`), judged. Refused: the hub takes none; TimeoutError: there is none after WAIT_S."""
    end = time.monotonic() + WAIT_S
    now = {"type": "cal", "action": "vision", "since": time.time()}  # (`since`: without the rows of the day)
    last = ask(now)["last"]
    while True:
        try:
            ask({"type": "cal", "action": "vision.measure"})
            break
        except Refused as e:
            if "busy (" not in str(e) or time.monotonic() > end:
                raise
        time.sleep(POLL_S)
    while (got := ask(now))["busy"]:
        if time.monotonic() > end:
            raise TimeoutError(f"no still within {WAIT_S:g} s")
        time.sleep(POLL_S)
    if got["last"] is None or (last is not None and got["last"]["at"] <= last["at"]):
        raise RuntimeError("the hub kept no row of the still")
    return got["last"]


def read(row: dict[str, Any]) -> Look:
    """A judged still's row as a Look. Away from home the camera's own error is as large as a loose leg."""
    why, off, plate = row["why"], row["e_deg"], None
    if row["ok"]:
        plate = zerocheck.plate_of(row, off)[0]
        if not slipguard.judged(row):
            why = f"the still does not fit the plate ({row['rms_px']:.1f} px, at most {TRUST_PX:g})"
        elif not zerocheck.near_home(plate):
            why = "the plate is away from home, where the camera cannot tell"
    return {
        "judged": why is None,
        "why": why,
        "off_deg": None if off is None else [round(x, 2) for x in off],
        "plate": None if plate is None else [round(float(x), 1) for x in plate],
    }


def loose(now: Look, before: Sequence[Look] = ()) -> str | None:
    """The legs that came loose, in a sentence for whoever repairs them (None: there is none, or it cannot tell). `before`: the looks of this round so far."""
    if not now["judged"]:
        return None
    off = np.asarray(now["off_deg"], float)
    first = next((x for x in before if x["judged"] and _same_pose(x, now)), None)
    slid = np.zeros(len(off)) if first is None else np.abs(off - first["off_deg"])
    legs = [
        f"leg index {i} (motor ID {i + 1}) "
        + ("" if first is None else f"slid {slid[i]:.1f}° in this round and ")
        + f"stands {abs(off[i]):.1f}° off its motor"
        for i in np.flatnonzero((np.abs(off) >= LOOSE_DEG) | (slid > SLID_DEG))
    ]
    if not legs:
        return None
    return (
        f"{'; '.join(legs)}. That is a loose leg, or a zero lost or set anew, and no run on it says anything of the control: "
        "look at its belt and clamp, then `cal recalibrate`"
    )


def _same_pose(a: Look, b: Look) -> bool:
    apart = np.subtract(a["plate"], b["plate"]) / ((BOX_HI - BOX_LO) / 2)
    return bool(np.abs(apart).max() <= SAME_POSE)


def farthest(looks: list[Look]) -> str | None:
    """Of the looks of a level, the leg that stood farthest off, in words, and how many of them were not judged and why the last was not (None: there
    were no looks)."""
    if not looks:
        return None
    seen = [x["off_deg"] for x in looks if x["judged"]]
    blind = [x["why"] for x in looks if not x["judged"]]
    said: list[str] = []
    if seen:
        off = np.abs(np.asarray(seen, float))
        k, leg = np.unravel_index(int(off.argmax()), off.shape)
        said.append(f"legs at most {off[k, leg]:.1f}° off (index {leg})")
    if blind:
        said.append(f"legs not judged in {len(blind)} of {len(looks)} looks ({blind[-1]})")
    return ", ".join(said)
