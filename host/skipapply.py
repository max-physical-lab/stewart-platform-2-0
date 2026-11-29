"""calrun.zero.apply{source: skip}: set a whole-tooth skip right, from the monitor's pending decision (06 P3.7).

Never automatic. The monitor only makes the pending decision (two trusted stills agree on the same whole teeth, the monitor armed with apply).
This write is the page's own act, under the lease, and it refuses unless: the pending decision is fresh (SKIP_TTL), it names the same legs, the
legs have not moved since the second still (rezero.STILL), the store has a board model that is not a twin, and the rev is the page's.

The truth is the current crank angle plus each leg's whole-tooth correction (ident/skiprule.correction, held in the pending decision); the write
is calverbs.zero_apply, the only re-zero. The sign-off (U3) of the wiring stays the user's.
"""

from __future__ import annotations

import time

import numpy as np

from host import calib as _calib
from host import calsign, calverbs
from host.calstore import CalStore
from host.crankrig.crankmap import Refused
from host.rigmap import to_target
from host.crankrig.verbs import legs_of
from host.rezero import STILL

SKIP_TTL = 10.0  # s: a pending skip is written only this soon after its second still (06 P3.7)


def signed() -> calsign.Verdict:
    """The wiring's sign-off (calrun.signoff; host/calsign.py, file_verdict: the file's own history and the wiring hash). A skip is set right
    only on a file the operator signed off against its wiring: without it the monitor only proposes (U3: Phase 2 apply is the user's to approve)."""
    path = _calib.default_path()
    try:
        return calsign.file_verdict(path, path.read_bytes(), CalStore(path).read())
    except (OSError, ValueError) as e:
        return calsign.Verdict(False, "missing", False, f"[missing] the calibration file cannot be read: {e}")


def apply(live, eng, msg: dict) -> str:
    mon = getattr(live, "skip", None)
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
    v = signed()
    if not v.ok:
        raise Refused(f"zero.apply source skip needs the wiring's sign-off (calrun.signoff): {v.msg}")
    model = (CalStore(_calib.default_path()).read().get("board") or {}).get("model")
    if not isinstance(model, dict) or model.get("twin_suspect"):
        raise Refused("no usable board model in the store (missing, or a twin): run calrun.fit baseline first")
    truth_q = q_now.copy()
    for i in legs:
        truth_q[i] = q_now[i] + np.radians(p.corrections[i])
    truth_theta = [float(x) for x in to_target("crank", np.degrees(truth_q))]  # calverbs.zero_apply takes θ (deg), as the page does
    out = calverbs.zero_apply(eng, legs, truth_theta, int(msg["expect_rev"]), False)
    mon.pending = None
    mon.record({"at": time.time(), "state": st.state, "action": "applied", "reason": f"zero.apply skip legs {legs}: {out}", "legs": legs,
                "e_deg": None, "rms_px": None, "verdicts": {}})
    return out
