"""The zeros check: a re-zero leaves the machine's zeros unverified, and nothing that drives or enables on them runs until a still taken
AFTER that re-zero reads every leg within the threshold of the camera (camera minus read, the crank's degrees).

The state is in the calibration file (`zeros`: the rev the re-zero made, and `checked`), so a hub restart reads it back (realsession open).
The check is the hub's own: the vision thread takes one trusted still when camd is up (visioncal `zerocheck` job); nothing waits for a person.
The store is the session's own calibration file (realsession `calib_path`), never the environment default.

The threshold is derived in threshold(): the camera model's own per-leg residual plus the noise of one still, rounded up."""

from __future__ import annotations

import math

import numpy as np

from host.cal.calstore import CalStore, Conflict, origin_of

ACTOR = "host:zerocheck"
# The store camera's residual: the largest |camera − read| a correctly zeroed leg shows on a verification still, measured at rev 92 with the
# drives off (docs/geometric-identification.md §9: leg 5 at pose 0, +2.0°). It is the model's error, not the zero's, so a check that
# requires less than this fails a correct zero forever (the deadlock the check must not have).
MODEL_RESIDUAL_DEG = 2.0


def threshold() -> float:
    """The bound per leg, deg: the model's residual (MODEL_RESIDUAL_DEG) plus three noise sd of one still (3 × 0.16° = 0.48°), rounded up
    to 0.1°: 2.5°. The incident's errors are 17.5° and 63.1° (7× and 25× over it), and a whole turn, 22.5°, is 9× over it. A zero the
    camera merely sees within noise and the model's own error passes; a wrong whole turn cannot."""
    from host.cal.camnoise import SIGMA_STILL_DEG
    return math.ceil((MODEL_RESIDUAL_DEG + 3 * SIGMA_STILL_DEG) * 10) / 10


def reason(z: dict) -> str:
    return f"zeros rev {z['rev']} unverified: a still taken after the re-zero must read every leg within {threshold():g}° of the camera"


def pending(doc: dict) -> dict | None:
    """The `zeros` a re-zero left unchecked, or None (nothing to check)."""
    z = doc.get("zeros")
    return z if isinstance(z, dict) and z.get("checked") is False else None


def pending_reason(store: CalStore) -> str | None:
    z = pending(store.read())
    return None if z is None else reason(z)


def frame_block(live) -> dict:
    why = getattr(live.session.machine, "zeros_unverified", None)
    return {"unverified": why is not None, "reason": why}


def gate(live) -> str | None:
    """Why a zero-dependent act (enable, a move that drives, a script) is refused now, or None. Asks for the check when camd is up; the
    refusal names what is missing when it is not."""
    why = getattr(live.session.machine, "zeros_unverified", None)
    if why is None:
        return None
    kick(live)
    if getattr(live, "vision", None) is None:
        return f"{why}; camd is not running (no camera): start it, the hub then takes the check still itself"
    return f"{why}; the hub takes the check still itself"


def kick(live) -> None:
    """Ask the vision thread for the check when the machine is unverified; a busy thread takes the next ask."""
    vc = getattr(live, "vision", None)
    if vc is None or getattr(live.session.machine, "zeros_unverified", None) is None:
        return
    try:
        vc.check_zeros()
    except ValueError:  # (busy: the next gate or the next job asks again)
        pass


def run(vc) -> dict:
    """The check, on the vision thread: one trusted still taken now, its camera-minus-read per leg against the threshold. Verified: the file's
    zeros are checked (for the rev they name) and the machine is free. Never raises."""
    from host.cal import calreads  # (the session's store: the writes' own file)
    from host.camera import visionzero  # (imported here: visionzero reaches the re-zero through the writes)
    s = vc.live.session
    store = calreads.store(s)
    z = pending(store.read())
    if z is None:
        return {"ok": True, "msg": "no zeros to check"}
    try:
        row = visionzero._still(vc, "zero check")
    except ValueError as e:
        return {"ok": False, "rev": z["rev"], "msg": f"zero check: {e}"}
    e = np.asarray(row["e_deg"], float)
    lim = threshold()
    off = [i for i in range(len(e)) if abs(e[i]) >= lim]
    if off:
        return {"ok": False, "rev": z["rev"], "legs": off, "e_deg": [round(float(x), 3) for x in e],
                "msg": f"legs {off} read {lim:g}° or more off the camera: the zeros stay unverified"}
    try:
        _mark(store, z["rev"], e)
    except Conflict as err:  # (a newer re-zero came since this still: its own check runs)
        return {"ok": False, "rev": z["rev"], "msg": f"a newer re-zero came since this check: {err}"}
    s.machine.zeros_unverified = None
    return {"ok": True, "rev": z["rev"], "e_deg": [round(float(x), 3) for x in e], "msg": "zeros verified against the camera"}


def _mark(store: CalStore, rev: int, e) -> None:
    def fn(doc: dict) -> None:
        if (doc.get("zeros") or {}).get("rev") != rev:
            raise Conflict(f"the file's zeros are not rev {rev}", "rev")
        doc["zeros"] = {"rev": rev, "checked": True, "e_deg": [round(float(x), 4) for x in e]}
    store.update(ACTOR, f"zeros rev {rev} verified by a still", fn, origin=origin_of("zerocheck", verb="zero.check"))
