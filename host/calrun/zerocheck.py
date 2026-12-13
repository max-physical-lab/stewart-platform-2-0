"""The zeros check: a re-zero leaves the machine's zeros unverified, and two separate bounds clear them. Each is judged on a still the hub takes
itself (the vision thread: visioncal's `zerocheck` job; nothing waits for a person).

Safety (`safe`, Enable and driving): every leg's camera-minus-read within SAFE_DEG. A crank turn is TURN_DEG (the gearbox, host/link/calmodel).
A correct zero reads at most MODEL_ERR_OFF_HOME_DEG (plus noise) at any pose; a zero wrong by a whole turn reads TURN_DEG − that or more. The
half turn is the midpoint between the two, so it needs no pose and it does not deadlock a correct zero taken off home.

Accuracy (`checked`, the zero is right to threshold()): a still near home (NEAR_HOME_RHO, the accepted region of
docs/geometric-identification.md §7), from a pose other than the re-zero's own truth source (a still at that pose agrees with itself).
Until then the zero is flagged (`zeros_accuracy`), not refused.

Safety without the camera (`imu`: camd down, or the dark: no trusted still). The plate IMU chooses every leg's whole turn by gravity and, where
gravity cannot tell, by a relative probe of each leg (host/calrun/imuturn.py `truth`, all six legs doubted; the drives on for it, stopped after).
The reads' own turns chosen alone mark the zeros safe, `by: "imu"`. Accuracy stays the camera's: the IMU's fine estimate of a zero is 1-1.5°
off (gyro, sweep6-1207) or loose (gravity: the yaw and height modes, 2026-12-07 study), so `checked` stays false until a still near home.

A re-zero of some legs owes the safety proof for those legs (and any still owed: `owed`); the others keep the verdict they had.

The state is in the calibration file (`zeros`: the rev the re-zero made, `legs` (whose safety is owed), `pose_deg` (the raw crank read at its
truth), `safe`, `checked`, `by`),
so a hub restart reads it back (realsession open). The store is the session's own calibration file (realsession `calib_path`)."""

from __future__ import annotations

import math
from collections.abc import Callable

import numpy as np

from host.base.refused import Refused
from host.cal import calib as _calib
from host.cal.calstore import CalStore, Conflict, origin_of
from host.calrun.trusted import trusted_still
from host.cal.camnoise import SIGMA_STILL_DEG, STILL
from host.calrun import calreads
from host.link.calmodel import TURN, TURN_DEG
from host.link.wire import N
from space.scene import home_pose

ACTOR = "host:zerocheck"
# Safety. The camera model's own crank error off home: 2–4.4° per leg (docs/geometric-identification.md §1, the worst measured). A correct
# zero reads within 4.4° + noise at any pose; a whole-turn error reads at least TURN_DEG − 4.4° = 18.1°. SAFE_DEG is their midpoint: a half turn.
MODEL_ERR_OFF_HOME_DEG = 4.4
SAFE_DEG = TURN_DEG / 2  # 11.25°
# Accuracy. The residual at pose 0 (rev 92, §9: leg 5, +2.0°). Inside the near-home window the held-out worst tip error is 2.57 mm (§7, ρ ≤ 0.75),
# which is 1.35° at 1° ≈ 1.9 mm (§0): inside the 2.0° the pose-0 residual gives. The window: ρ ≤ 0.75 of the recorder box's half widths.
MODEL_RESIDUAL_DEG = 2.0
NEAR_HOME_RHO = 0.75


def threshold() -> float:
    """The accuracy bound per leg, deg: the model's residual (MODEL_RESIDUAL_DEG) plus three noise sd of one still (3 × 0.16° = 0.48°), rounded up
    to 0.1°: 2.5°. A zero the camera sees within noise and the model's own error passes; a zero off by a few degrees does not."""
    return math.ceil((MODEL_RESIDUAL_DEG + 3 * SIGMA_STILL_DEG) * 10) / 10


def near_home(plate) -> bool:
    """The still's plate pose (mm, deg; the judge's `plate`) within NEAR_HOME_RHO of home: the largest axis's distance from home over the box's
    half width (the measure docs/geometric-identification.md §7 uses). No plate: not near home."""
    if plate is None:
        return False
    from host.cal.geomsolve import BOX_HI, BOX_LO  # lazy: heavy library (scipy.optimize, 7 s cold: the solver's box)

    half = (BOX_HI - BOX_LO) / 2
    return bool(np.abs((np.asarray(plate, float) - home_pose()) / half).max() <= NEAR_HOME_RHO)


def same_pose(read_deg, z: dict) -> bool:
    """The still's raw crank read is the re-zero's own truth pose (within what a still at rest reads: STILL). A marker with no recorded pose
    (written before the pose was kept) cannot show a still is from another pose, so it counts as the same."""
    pose = z.get("pose_deg")
    if pose is None:
        return True
    return bool(np.abs(np.asarray(read_deg, float) - np.asarray(pose, float)).max() < math.degrees(STILL))


def owed(z: dict | None, legs) -> list[int]:
    """The legs whose safety a re-zero of `legs` leaves to prove, over the marker `z` it replaces: those, plus what `z` still owed (a marker not
    safe that names no legs, or one a slip guard marked, owes all)."""
    out = {int(i) for i in legs}
    if z is not None and not z.get("safe"):
        out |= {int(i) for i in z["legs"]} if "legs" in z else set(range(N))
    return sorted(out)


def same_zeros(a, b) -> bool:
    """The two files' `zero` alike: every read is calibrated the same (calibrated = read + zero). Says nothing of the whole turns the board holds:
    a cold boot's are judged by the wait's witnesses (host/served/realturn.py), a restore's in `after_restore`."""
    return a is not None and b is not None and bool(np.allclose(a, b, rtol=0.0, atol=1e-9))


def after_restore(before: dict, doc: dict) -> None:
    """The store's `adjust` of a restore: restored zeros or whole turns that differ from the file they replace were never read against the machine as it
    is (the marker restored with them was another file's verdict, and a later re-zero of a few legs would owe only those), so the zeros are unsafe and
    unchecked with every leg owed (no `legs`; the camera or the IMU proves them before Enable, #628). The whole turns count because the host sends a
    restore's to the running board as an ORIGIN (host/link/linksup.py `_relabel`): the legs read 22.5 deg a turn off. Both the same: the marker the
    restored file holds stands."""
    if same_zeros(doc.get("zero"), before.get("zero")) and doc.get("turns") == before.get("turns"):
        return
    doc["zeros"] = {"rev": int(doc.get("rev", 0)) + 1, "safe": False, "checked": False, "why": "restored zeros: not read against the machine"}


def flags(z: dict | None) -> tuple[str | None, str | None]:
    """The machine's two flags for the file's zeros marker: (safety refusal, accuracy flag); None each when there is nothing to check."""
    if not isinstance(z, dict) or z.get("checked") is not False:
        return None, None
    safety = (
        None
        if z.get("safe")
        else (
            f"zeros rev {z['rev']} unverified: a still must read every leg within {SAFE_DEG:g}° of the camera before Enable and driving (a whole turn is {TURN_DEG:g}°)"
        )
    )
    return safety, f"zeros rev {z['rev']} not verified to {threshold():g}°: a still near home, from another pose, must agree"


def pending(doc: dict) -> dict | None:
    """The `zeros` a re-zero left unverified for accuracy, or None (nothing to check)."""
    z = doc.get("zeros")
    return z if isinstance(z, dict) and z.get("checked") is False else None


def restore_flags(machine, store_of: Callable[[], CalStore]) -> None:
    """At open: the machine's flags from the file's marker (a restart does not forget an unverified zero). A file that cannot be read leaves the
    zeros refused: they are not known to be checked."""
    try:
        machine.zeros_unverified, machine.zeros_accuracy = flags(store_of().read().get("zeros"))
    except Exception as e:  # noqa: BLE001 (an unreadable file: the zeros are not known to be checked)
        machine.zeros_unverified, machine.zeros_accuracy = f"zeros unknown: the calibration file cannot be read ({e})", None


def frame_block(live) -> dict:
    m = live.session.machine
    return {"unverified": m.zeros_unverified is not None, "reason": m.zeros_unverified, "accuracy": m.zeros_accuracy}


def run(vc) -> dict:
    """The check, on the vision thread: one trusted still taken now. Safety first (a leg a half turn off refuses it); then accuracy (near home,
    not the re-zero's pose, within threshold()). Without a trusted still the plate IMU decides the safety bound alone (`run_imu`). Never raises.
    The one place the zeros marker is written (`_mark`): the verdicts below only read."""
    s = vc.live.session
    store = calreads.store(s)
    before = s.machine.zeros_unverified  # (the refusal this check may clear: one set after this, the slip guard's, is not it)
    z = pending(store.read())
    if z is None:
        return {"ok": True, "msg": "no zeros to check"}
    by, miss = "camera", None
    try:
        row = trusted_still(vc, "zero check")
    except ValueError as err:
        row, by, miss = None, "imu", f"no camera still ({err})"
        if refused := _no_still(vc, z, err, miss, before):
            return refused
        e, why = np.zeros(len(s.calib.zero_error)), miss  # (the IMU's verdict is the safety bound: every leg's own whole turn; accuracy stays flagged)
    if row is not None:
        e = np.asarray(row["e_deg"], float)
        if refused := _camera_refusal(e, z):
            return refused
        why = _accuracy_refusal(row, z, e)
    if s.machine.zeros_unverified != before:  # the slip guard refused the zeros while the still was taken: its refusal stands, nothing written
        return {"ok": False, "rev": z["rev"], "msg": f"refused while this check ran: {s.machine.zeros_unverified}"}
    if not z.get("safe") or why is None:  # (a still that only repeats the safety verdict writes nothing)
        try:
            adopt_rev(s, _mark(store, z, e, accurate=why is None, by=by))
        except Conflict as err:  # (a newer re-zero, or the slip guard, changed the marker since this still: the next check reads it)
            return {"ok": False, "rev": z["rev"], "msg": f"the zeros marker changed since this check: {err}"}
    if not vc.slip.clear_if(s.machine, before):  # the slip guard refused the zeros while this check ran: its refusal stands
        return {"ok": False, "rev": z["rev"], "msg": f"refused while this check ran: {s.machine.zeros_unverified}"}
    s.machine.zeros_accuracy = None if why is None else flags(z)[1]
    if miss is not None:
        return {"ok": True, "rev": z["rev"], "by": "imu", "msg": f"zeros safe by the IMU (no whole turn; {miss}), accuracy unverified", "accurate": False}
    msg = "zeros verified against the camera" if why is None else f"zeros safe (no whole turn), accuracy unverified: {why}"
    return {"ok": True, "rev": z["rev"], "e_deg": [round(float(x), 3) for x in e], "msg": msg, "accurate": why is None}


def _camera_refusal(e, z: dict) -> dict | None:
    """The refusal when a leg reads SAFE_DEG or more off the camera (a whole turn is wrong), else None."""
    if off := [i for i in range(len(e)) if abs(e[i]) >= SAFE_DEG]:
        return {
            "ok": False,
            "rev": z["rev"],
            "legs": off,
            "e_deg": [round(float(x), 3) for x in e],
            "msg": f"legs {off} read {SAFE_DEG:g}° or more off the camera: a whole turn is wrong, the zeros stay unverified",
        }
    return None


def _no_still(vc, z: dict, e: ValueError, why_not_camera: str, before) -> dict | None:
    """No trusted still. Zeros the file already marks safe have nothing left for the IMU to decide: the machine's refusal follows the file
    (a restore or a restart that left the old flag in memory, #586), and the accuracy the camera owes stays flagged. Zeros not yet safe: the
    IMU decides the safety bound (not accuracy alone, and not after a stop). A refusal, or None: the IMU found no leg a turn off."""
    if vc.stopping():
        return {"ok": False, "rev": z["rev"], "msg": f"zero check: {e}"}
    if z.get("safe"):
        s = vc.live.session
        if not vc.slip.unwritten and vc.slip.clear_if(s.machine, before):  # (a trip whose marker never reached the file stands: the file is not its source)
            s.machine.zeros_accuracy = flags(z)[1]
            return {
                "ok": False,
                "rev": z["rev"],
                "safe": True,
                "msg": f"zero check: {e}; the zeros are safe in the file, so Enable is no longer refused; accuracy stays unverified",
            }
        return {"ok": False, "rev": z["rev"], "msg": f"zero check: {e}"}
    return run_imu(vc, z, why_not_camera)


def run_imu(vc, z: dict, why_not_camera: str) -> dict | None:
    """The safety half of the check by the plate IMU (see the module): never raises. A refusal, or None when the own whole turn of every leg the
    marker owes is the IMU's one choice (the caller marks the zeros safe)."""
    from host.calrun import imuturn  # lazy: scipy

    live = vc.live
    s, epoch = live.session, live.stops.epoch
    q = np.asarray(s.machine.status().q, float) + s.calib.zero_error
    try:
        out = imuturn.truth(s, list(z.get("legs", range(len(q)))), lambda: vc.stopping() or live.stops.came_since(epoch), writes=False)
    except (Refused, ValueError) as e:  # (ValueError: the machine's own refusals, e.g. a power command)
        return {"ok": False, "rev": z["rev"], "by": "imu", "msg": f"zero check: {why_not_camera}; the IMU: {e}"}
    now = np.asarray(s.machine.status().q, float) + s.calib.zero_error  # (the probes put the legs back: the reads after them)
    k = np.rint((out - now) / TURN).astype(int)
    if off := [int(i) for i in np.flatnonzero(k)]:
        return {
            "ok": False,
            "rev": z["rev"],
            "by": "imu",
            "legs": off,
            "turns": k.tolist(),
            "msg": f"the IMU puts legs {off} a whole turn off ({k.tolist()}): the zeros stay unverified (calrun.zero.apply source imu fixes them)",
        }
    return None


def _plate_of(row: dict, e) -> tuple[np.ndarray | None, str | None]:
    """The still's plate pose (mm, deg) and why there is none. The judge's own (the identified geometry's); the handheld board model gives none
    (its pose is not the host's camera pose, host/calrun/skipwatch.py), so the pose is the FK of the cranks the camera implies (read + e): the
    plate where the camera puts it, in the rig's own kinematics. None when those cranks reach no pose."""
    if (plate := row.get("plate")) is not None:
        return np.asarray(plate, float), None
    from core.rig import rig_of  # lazy: the rig
    from kin.crank import CrankIK  # lazy: numba

    try:
        return CrankIK(rig_of()).forward(np.radians(np.asarray(row["read_deg"], float) + np.asarray(e, float)), guess=home_pose()), None
    except ValueError as err:
        return None, str(err)


def _accuracy_refusal(row: dict, z: dict, e) -> str | None:
    """Why this still does not verify the zero's accuracy, or None when it does."""
    plate, why = _plate_of(row, e)
    if plate is None:
        return f"the camera's cranks reach no plate pose ({why}), so the still cannot be placed near home"
    if not near_home(plate):
        return "the still is not near home"
    if same_pose(row["read_deg"], z):
        return "the still is at the re-zero's own pose (it would agree with itself)"
    if (worst := float(np.abs(e).max())) >= threshold():
        return f"a leg reads {worst:.2f}° off the camera (threshold {threshold():g}°)"
    return None


def adopt_rev(s, doc: dict) -> None:
    """The marker write moved only the file's rev (its `zeros` key): the session's memory takes it, so the rev a page or CLI read from the file
    is the rev zero.apply compares against. Skipped when a publish moved the memory meanwhile (that writer adopted the file's own rev)."""
    with s.runner.lock:
        if s.calib.rev == doc["rev"] - 1:
            s.calib = _calib.adopt(s.calib, doc, s.calib.zero)


def mark_unsafe(store: CalStore, e, why: str) -> dict:
    """The zeros marked unsafe (host/calrun/slipguard.py: a leg slipped past its encoder): the marker's rev kept (the file's rev when there
    is none), `safe` and `checked` false, so a restart refuses Enable too and `run` checks them again."""

    def fn(doc: dict) -> None:
        z = {k: v for k, v in (doc.get("zeros") or {}).items() if k != "legs"}  # (a slip owes every leg's proof again)
        doc["zeros"] = {**z, "rev": z.get("rev", doc.get("rev")), "safe": False, "checked": False, "e_deg": [round(float(x), 4) for x in e], "why": why}

    return store.update(ACTOR, f"zeros unsafe: {why}", fn, origin=origin_of("slipguard"))


def owe(s, why: str) -> None:
    """Every leg's whole turn to be proven again before Enable (a turn the plate IMU picked with no camera, #907): the machine refuses at once,
    then the file's marker, so a restart refuses too."""
    with s.runner.lock:
        s.machine.zeros_unverified = why
    adopt_rev(s, mark_unsafe(calreads.store(s), (), why))


def _mark(store: CalStore, z: dict, e, accurate: bool, by: str = "camera") -> dict:
    """The marker `z` (as `run` read it before its still) marked safe (and accurate). Compare-and-set: a marker changed since (a re-zero, or
    the slip guard marking it unsafe while the still was taken) is a Conflict, and nothing is written."""
    rev = z["rev"]

    def fn(doc: dict) -> None:
        if doc.get("zeros") != z:
            raise Conflict(f"the file's zeros marker changed since the check began (rev {rev})", "zeros")
        kept = {k: v for k, v in z.items() if k not in ("why", "legs")}  # (safe: nothing owed; a slip guard's reason is cleared with it)
        doc["zeros"] = {**kept, "safe": True, "checked": accurate, "e_deg": [round(float(x), 4) for x in e], "by": by}

    what = "verified by a still" if accurate else f"safe by the {by}: no whole turn is wrong (accuracy still unverified)"
    return store.update(ACTOR, f"zeros rev {rev} {what}", fn, origin=origin_of("zerocheck", verb="zero.check"))
