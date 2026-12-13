"""calrun.zero.apply{source: skip}: set a whole-tooth skip right, from the monitor's pending decision.

Never automatic. The monitor only makes the pending decision (two trusted stills agree on the same whole teeth, the monitor armed with apply).
This write is the page's own act, under the lease, and it refuses unless: the pending decision is fresh (SKIP_TTL), it names the same legs, the
legs have not moved since the second still (camnoise.STILL), the store has a board model that is not a twin, and the rev is the page's.

The truth is the current crank angle plus each leg's whole-tooth correction (ident/skiprule.correction, held in the pending decision); the write
is calwrites.zero_apply, the only re-zero.
"""

from __future__ import annotations

import time

import numpy as np

from host.cal import calib as _calib
from host.calrun import calwrites
from host.cal.calstore import CalStore, origin_of
from host.base.refused import Refused
from host.rules.applied import APPLY_NEXT
from host.rules.rigmap import to_target
from host.cranklevel.rigverbs import legs_of
from host.cal.camnoise import STILL

SKIP_TTL = 10.0  # s: a pending skip is written only this soon after its second still


def apply(live, eng, msg: dict, origin: dict | None = None, epoch: int | None = None) -> str:
    mon = live.skip
    if mon is None:
        raise Refused("zero.apply source skip: this machine is not a crank-level rig")
    p = mon.pending
    if p is None:
        raise Refused("no skip pending: a skip waits for two stills that agree (calrun.skip.watch: on, with apply)")
    age = time.monotonic() - p.at
    if age > SKIP_TTL:
        raise Refused(f"the pending skip is {age:.1f} s old (over {SKIP_TTL:g} s): the stills must be taken again")
    legs = sorted(legs_of(msg["legs"]))
    if legs != sorted(p.legs):
        raise Refused(f"legs {legs} are not the pending skip's {sorted(p.legs)}")
    st = eng.m.status()
    q_now = np.asarray(st.q, float) + np.asarray(eng.s.calib.zero_error, float)
    moved = np.abs(q_now - np.asarray(p.q2, float))
    if moved.max() >= STILL:
        i = int(moved.argmax())
        raise Refused(f"leg {i} moved {moved[i]:.4f} rad since the second still (STILL {STILL:.4f}): not at rest")
    if eng.s.applied.geom is None:  # the skip was judged on the legs the session drives (host/camera/visionwork.py): else the board model
        bm = CalStore(_calib.default_path()).read().get("board", {}).get("model")
        if not isinstance(bm, dict) or bm.get("twin_suspect"):
            raise Refused(
                f"no usable vision model (the session drives no identification, and the store's board model is none or a twin): run calrun.fit baseline, or fit geom ({APPLY_NEXT})"
            )
    truth_q = q_now.copy()
    for i in legs:
        truth_q[i] = q_now[i] + np.radians(p.corrections[i])
    truth_theta = [float(x) for x in to_target("crank", np.degrees(truth_q))]  # calwrites.zero_apply takes θ (deg), as the page does
    out = calwrites.zero_apply(
        eng,
        legs,
        truth_theta,
        calwrites.expect_rev(msg),
        False,
        source="skip",
        origin=origin or origin_of("skip", verb="calrun.zero.apply"),
        stops=live.stops,
        epoch=epoch,
    )
    mon.pending = None
    mon.record(
        {
            "at": time.time(),
            "state": st.state,
            "action": "applied",
            "reason": f"zero.apply skip legs {legs}: {out}",
            "legs": legs,
            "e_deg": None,
            "rms_px": None,
            "verdicts": {},
        }
    )
    return out
