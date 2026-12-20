"""The zeros check: a camera still that verifies the zeros, or leaves them doubted (the calibration rewrite, phase 2).

The zeros state is in the calibration file (`zeros`, host/rules/zeros.py): trusted(vision, rev) when a camera still verified them, doubted
(reason, legs, rev, pose_deg) otherwise. Enable and status read that state and nothing else. The still is taken by the hub itself (the vision
thread: visioncal's `zerocheck` job; nothing waits for a person). The board vision calibration verifies its own zeros (host/calrun/zerostate.py).

Safety (Enable's whole-turn bound): every leg's camera-minus-read within SAFE_DEG. A crank turn is TURN_DEG (the gearbox, host/link/calmodel).
A correct zero reads at most MODEL_ERR_OFF_HOME_DEG (plus noise) at any pose; a zero wrong by a whole turn reads TURN_DEG − that or more. The
half turn is the midpoint between the two, so it needs no pose.

Accuracy (trusted): a still near home (NEAR_HOME_RHO, the accepted region of docs/geometric-identification.md §7), from a pose other than the
re-zero's own truth source (`pose_deg`: a still at that pose agrees with itself).

Without a camera still the zeros stay doubted: the plate IMU only detects (host/calrun/tiltwatch.py), the board's vision calibration is the one truth."""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any, Protocol

import numpy as np

from host.base.linkvocab import N
from host.cal import calib as _calib
from host.cal.calstore import CalStore, Conflict, origin_of
from host.cal.camnoise import SIGMA_STILL_DEG, STILL
from host.calrun import calreads
from host.calrun.trusted import trusted_still
from host.link.calmodel import TURN_DEG
from host.link.readhist import running_zero
from host.machine.machine import zeros_refusal
from host.rules import zeros
from space.scene import home_pose

ACTOR = "host:zerocheck"
RESTORED_UNREAD = "restored zeros: not read against the machine"  # a restore that moved the zeros or the turns: doubted until a still reads them
# Safety. The camera model's own crank error off home: 2–4.4° per leg (docs/geometric-identification.md §1, the worst measured). A correct
# zero reads within 4.4° + noise at any pose; a whole-turn error reads at least TURN_DEG − 4.4° = 18.1°. SAFE_DEG is their midpoint: a half turn.
# It is also the rounding edge of every whole-turn write (rezero.py:375, boardhome.py:103: a leg's error rounds to the nearest turn, which flips at
# TURN_DEG / 2). A leg at that edge is refused, correctly: −11.28° at rev 2063 is that wrap-edge signature, not a larger error.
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


def same_pose(read_deg, z: dict, zero_rad) -> bool:
    """Compare the still and the re-zero in raw crank degrees within STILL. Without a recorded pose,
    the still cannot establish that the plate moved."""
    pose = z.get("pose_deg")
    if pose is None:
        return True
    raw_deg = np.asarray(read_deg, float) - np.degrees(zero_rad)
    return bool(np.abs(raw_deg - np.asarray(pose, float)).max() < math.degrees(STILL))


def owed(z: dict | None, legs) -> list[int]:
    """The legs whose safety a re-zero of `legs` leaves to prove, over the zeros block `z` it replaces: those, plus what a doubted `z` still owed
    (a doubted block that names no legs owes all). A trusted `z` owes nothing more."""
    out = {int(i) for i in legs}
    if z is not None:
        state = zeros.Zeros.from_doc({"zeros": z})
        if state.state != zeros.TRUSTED:
            out |= set(state.legs) if state.legs else set(range(N))
    return sorted(out)


def same_zeros(a, b) -> bool:
    """The two files' `zero` alike: every read is calibrated the same (calibrated = read + zero). Says nothing of the whole turns the board holds:
    a cold boot's are judged by the wait's witnesses (host/served/realturn.py), a restore's in `after_restore`."""
    return a is not None and b is not None and bool(np.allclose(a, b, rtol=0.0, atol=1e-9))


def after_restore(before: dict, doc: dict) -> None:
    """The store's `adjust` of a restore: restored zeros or whole turns that differ from the file they replace were never read against the machine
    as it is (a later re-zero of a few legs would owe only those), so the zeros are doubted until a still reads them (#628). The whole turns count
    because the host sends a restore's to the running board as an ORIGIN (host/rtclient/machine.py `origin`): the legs read 22.5 deg a turn off.
    Both the same: the zeros block the restored file holds stands."""
    if same_zeros(doc.get("zero"), before.get("zero")) and doc.get("turns") == before.get("turns"):
        return
    doc["zeros"] = zeros.Zeros(zeros.DOUBTED, reason=RESTORED_UNREAD, rev=int(doc.get("rev", 0)) + 1).to_doc()


def flags(z: dict | None) -> str | None:
    """The machine's refusal for the file's zeros block: None when trusted, else the doubted reason and the one remedy. A zero is trusted (a camera
    verified it) or doubted: there is no third state."""
    return zeros.Zeros.from_doc({"zeros": z}).refusal()


def pending(doc: dict) -> dict | None:
    """The zeros block while its state is doubted (a still may verify it), or None: nothing to check."""
    z = doc.get("zeros")
    return z if isinstance(z, dict) and zeros.Zeros.from_doc(doc).state == zeros.DOUBTED else None


class _Reader(Protocol):
    """What restore_flags reads a file's zeros from: a calibration store, or a fake of one (tests)."""

    def read(self) -> dict[str, Any]: ...


def restore_flags(machine, store_of: Callable[[], _Reader]) -> None:
    """At open: the machine's refusal from the file's zeros state (a restart does not forget a doubted zero). A file that cannot be read leaves
    the zeros refused: they are not known to be trusted."""
    # a doubt read from the file ends the turns-proven state first (host/rules/zeros.py)
    zeros.end_turns_proven(machine)
    try:
        machine.zeros_unverified = flags(store_of().read().get("zeros"))
    except Exception as e:  # noqa: BLE001 (an unreadable file: the zeros are not known to be trusted)
        machine.zeros_unverified = f"zeros unknown: the calibration file cannot be read ({e})"


def frame_block(live) -> dict:
    m = live.session.machine
    why = zeros_refusal(m.zeros_unverified, m.zeros_injected)
    stage = zeros.trust_of(m)
    if stage is zeros.ZeroTrust.WHOLE_TURNS:
        next_action = "enable, move --target home, stop, then cal vision-apply"
    elif m.zeros_injected is not None:
        next_action = "cal zeros-clear"
    elif stage is zeros.ZeroTrust.UNCONFIRMED:
        next_action = "cal vision-apply"
    else:
        next_action = None
    return {
        "stage": stage,
        "next": next_action,
        "unverified": why is not None,
        "reason": why,
        "injected": m.zeros_injected is not None,
    }


def run(vc) -> dict:
    """The check, on the vision thread: one trusted still taken now. Safety first (a leg a half turn off refuses it); then accuracy (near home,
    not the re-zero's pose, within threshold()). Trusted only when both pass (`_mark`). Without a camera still the zeros stay doubted. Never raises."""
    s = vc.live.session
    # a zero check ends the turns-proven state; a still that proves the turns sets it again (host/rules/zeros.py)
    zeros.end_turns_proven(s.machine)
    epoch = zeros.turns_epoch(s.machine)  # an end after this point voids the proof the still makes
    store = calreads.store(s)
    before = (
        s.machine.zeros_unverified
    )  # (the refusal this check may clear: one set after this, the slip guard's, is not it)
    z = pending(store.read())
    if z is None:
        return {"ok": True, "msg": "no zeros to check"}
    zero = running_zero(s).copy()
    try:
        row = trusted_still(vc, "zero check")
    except ValueError as err:
        if vc.stopping():
            return {"ok": False, "rev": z.get("rev"), "msg": f"zero check: {err}"}
        return {
            "ok": False,
            "rev": z.get("rev"),
            "msg": f"zero check: no camera still ({err}): the zeros stay doubted until a camera still verifies them",
        }
    e = np.asarray(row["e_deg"], float)
    if refused := _camera_refusal(e, z):
        return refused
    why = accuracy_refusal(row, z, e, zero)
    changed = not np.array_equal(zero, running_zero(s))  # a zero written during the still: no proof from it
    if changed:
        why = "the host zero changed while taking the still"
    if (
        s.machine.zeros_unverified != before
    ):  # the slip guard refused the zeros while the still was taken: its refusal stands, nothing written
        return {"ok": False, "rev": z.get("rev"), "msg": f"refused while this check ran: {s.machine.zeros_unverified}"}
    if why is not None:  # safe, not verified: the zeros stay doubted (nothing written)
        if not changed:  # the whole turns at rest; void if an end of the state ran during the still
            zeros.prove_turns_unless_ended(s.machine, zeros.still_proves_turns(e, SAFE_DEG), epoch)
        return {
            "ok": False,
            "rev": z.get("rev"),
            "e_deg": [round(float(x), 3) for x in e],
            "accurate": False,
            "msg": f"zeros not verified: {why}",
        }
    try:
        adopt_rev(s, _mark(store, z))
    except (
        Conflict
    ) as err:  # (a newer re-zero, or the slip guard, changed the zeros since this still: the next check reads them)
        return {"ok": False, "rev": z.get("rev"), "msg": f"the zeros changed since this check: {err}"}
    if not vc.slip.clear_if(
        s.machine, before
    ):  # the slip guard refused the zeros while this check ran: its refusal stands
        return {"ok": False, "rev": z.get("rev"), "msg": f"refused while this check ran: {s.machine.zeros_unverified}"}
    return {
        "ok": True,
        "rev": z.get("rev"),
        "e_deg": [round(float(x), 3) for x in e],
        "accurate": True,
        "msg": "zeros verified against the camera",
    }


def _camera_refusal(e, z: dict) -> dict | None:
    """The refusal when a leg reads SAFE_DEG or more off the camera (a whole turn is wrong), else None."""
    if off := [i for i in range(len(e)) if abs(e[i]) >= SAFE_DEG]:
        return {
            "ok": False,
            "rev": z.get("rev"),
            "legs": off,
            "e_deg": [round(float(x), 3) for x in e],
            "msg": f"legs {off} read {SAFE_DEG:g}° or more off the camera: a whole turn is wrong, the zeros stay doubted",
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
        return CrankIK(rig_of()).forward(
            np.radians(np.asarray(row["read_deg"], float) + np.asarray(e, float)), guess=home_pose()
        ), None
    except ValueError as err:
        return None, str(err)


def accuracy_refusal(row: dict, z: dict, e, zero_rad) -> str | None:
    """Why this still does not verify the zeros' accuracy, or None when it does."""
    plate, why = _plate_of(row, e)
    if plate is None:
        return f"the camera's cranks reach no plate pose ({why}), so the still cannot be placed near home"
    if not near_home(plate):
        return "the still is not near home"
    if same_pose(row["read_deg"], z, zero_rad):
        return "the still is at the re-zero's own pose (it would agree with itself)"
    if (worst := float(np.abs(e).max())) >= threshold():
        return f"a leg reads {worst:.2f}° off the camera (threshold {threshold():g}°)"
    return None


def adopt_rev(s, doc: dict) -> None:
    """The write moved only the file's rev (its `zeros` block): the session's memory takes it, so the rev a page or CLI read from the file is the
    rev zero.apply compares against. Skipped when a publish moved the memory meanwhile (that writer adopted the file's own rev)."""
    # new zeros: what was proven about the old ones stands no more (host/rules/zeros.py)
    zeros.end_turns_proven(s.machine)
    with s.runner.lock:
        if s.calib.rev == doc["rev"] - 1:
            s.calib = _calib.adopt(s.calib, doc, s.calib.zero)


def mark_unsafe(store: CalStore, e, why: str) -> dict:
    """The zeros doubted by a slip (host/calrun/slipguard.py: a leg slipped past its encoder): every leg owed again (no legs named), the reason
    kept, and the pose the zeros were taken at kept for the next camera still."""

    def fn(doc: dict) -> None:
        raw = doc.get("zeros")
        z: dict[str, Any] = raw if isinstance(raw, dict) else {}
        pose = z.get("pose_deg")
        doc["zeros"] = zeros.Zeros(
            zeros.DOUBTED,
            reason=why,
            rev=z.get("rev", doc.get("rev")),
            pose_deg=None if pose is None else tuple(float(x) for x in pose),
        ).to_doc()

    return store.update(ACTOR, f"zeros unsafe: {why}", fn, origin=origin_of("slipguard"))


def owe(s, why: str, hold: Callable[[str], None] | None = None) -> None:
    """Every leg's zeros doubted until a camera still verifies them (the zero tilt watch doubts them, host/calrun/tiltwatch.py): the machine refuses at
    once, then the file's state, so a restart refuses too."""
    with s.runner.lock:
        # a tilt doubt ends the turns-proven state before it is set (host/rules/zeros.py)
        zeros.end_turns_proven(s.machine)
        s.machine.zeros_unverified = why
    if hold is not None:
        hold(why)
    adopt_rev(s, mark_unsafe(calreads.store(s), (), why))


def _mark(store: CalStore, z: dict) -> dict:
    """The trusted state, written over the doubted block `z` the check read: the camera still verified the zeros. Compare-and-set: a block changed
    since (a re-zero, or the slip guard marking it unsafe while the still was taken) is a Conflict, and nothing is written."""
    rev = z.get("rev")

    def fn(doc: dict) -> None:
        if doc.get("zeros") != z:
            raise Conflict(f"the file's zeros changed since the check began (rev {rev})", "zeros")
        doc["zeros"] = zeros.Zeros(zeros.TRUSTED, source=zeros.VISION, rev=int(doc.get("rev", 0)) + 1).to_doc()

    return store.update(
        ACTOR, f"zeros rev {rev} verified by a still", fn, origin=origin_of("zerocheck", verb="zero.check")
    )
