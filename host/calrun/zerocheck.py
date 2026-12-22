"""The zeros check: a camera still that verifies the zeros, or leaves them doubted with their whole turns proven (the calibration rewrite, phase 2).

The zeros state is in the calibration file (`zeros`, host/rules/zeros.py): trusted(vision, rev) when a camera still near home verified them,
doubted (reason, legs, rev, pose_deg) otherwise; the turns-proven state (in memory, host/rules/zeros.py) is the fraction-pending middle: the whole
turns are proven, the zeros still doubted. Enable and status read that state and nothing else. The still is taken by the hub itself (the vision
thread: visioncal's `zerocheck` job; nothing waits for a person). The camera is the absolute authority for the crank angles, gated by its own
quality (host/camera/visioncal.py one()) and by where its model is accurate (#1690): a still near home (`near_home`) writes every leg's fraction
from the camera, trusted by the same commit; a still away from home writes whole turns only (keep_fraction, host/calrun/rezero.py: the encoder
keeps its fraction, and its turn too unless the camera is OFF_HOME_DEG or more off it), proves the turns, and leaves the zeros doubted. No encoder
agreement gates either write. No check ever stops a held machine: off or stopped only, refused while `on` at write time as well
(host/calrun/calwrites.py, host/calrun/rezero.py), and the write verifies the drives still read the still's reads and plans from them
(rezero WRITE_MATCH). An off-home still whose whole turns are already the file's proves them in memory only: no ORIGIN, no rev bump.

Safety (the whole-turn bound): `limit_deg`. A crank turn is TURN_DEG (the gearbox, host/link/calmodel). Slip detection (slipguard)
raises a doubt when camera rows put a leg that far off its encoder; the doubt is cleared by the next camera write, never by a veto on it.

Without a camera still the zeros stay doubted: the plate IMU only detects (host/calrun/tiltwatch.py), the board's vision calibration is the one truth."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

import numpy as np

from host.base.linkvocab import N
from host.cal import calib as _calib
from host.cal.calstore import CalStore, origin_of
from host.cal.zerogate import check_blocker
from host.calrun import calreads
from host.cal.visionlimits import BOX_HI, BOX_LO
from host.calrun.trusted import trusted_still
from host.link.calmodel import TURN_DEG
from host.machine.machine import zeros_refusal
from host.rules import zeros
from space.scene import home_pose

ACTOR = "host:zerocheck"
RESTORED_UNREAD = "restored encoder reference needs camera verification"
# The camera disagrees with an encoder (a slip, or a wrong whole turn) from SAFE_DEG on near home, where its crank is good to 0.34° (p95), and from
# OFF_HOME_DEG on elsewhere, where its own error is large: the bench's log of 12-14..12-22 (8653 trusted rows) has correct zeros up to 14.5° off
# at the park pose, no row between 14.5° and 22.5°, and every row of a real fault from 38° on (docs/pitfalls.md#camera-off-home).
SAFE_DEG = TURN_DEG / 2  # 11.25°
OFF_HOME_DEG = 0.75 * TURN_DEG  # 16.875°
# Accuracy (#1690): the accepted region of the camera model (docs/geometric-identification.md §7, ρ ≤ 0.75: held-out p95 0.34° near home against
# ~4° per leg at the rest pose). Only stills inside it write a fraction; away from home the camera picks whole turns only.
NEAR_HOME_RHO = 0.75


def near_home(plate) -> bool:
    """The still's plate pose (mm, deg; the judge's `plate`) within NEAR_HOME_RHO of home: the largest axis's distance from home over the box's
    half width (the measure docs/geometric-identification.md §7 uses). No plate: not near home."""
    if plate is None:
        return False
    half = (BOX_HI - BOX_LO) / 2
    return bool(np.abs((np.asarray(plate, float) - home_pose()) / half).max() <= NEAR_HOME_RHO)


def limit_deg(plate) -> float:
    """How far (deg) a camera crank must be from its encoder, at this plate pose, before the camera's word counts against the encoder: the one bound
    of the slip alarm, the turns proof and a whole-turn write."""
    return SAFE_DEG if near_home(plate) else OFF_HOME_DEG


def row_limit(row: dict) -> float:
    """`limit_deg` at the pose a judged row was taken at: the still's own, else the one its cranks give (`plate_of`)."""
    if row.get("plate") is None and row.get("read_deg") is None:
        return limit_deg(None)
    return limit_deg(plate_of(row, row["e_deg"])[0])


def turns_off(gap_deg, limit: float = OFF_HOME_DEG) -> np.ndarray:
    """The whole turns a camera-minus-encoder gap (deg, per leg) is worth: none below `limit`, where the gap may be the camera's own error."""
    gap = np.asarray(gap_deg, float)
    return np.where(np.abs(gap) < limit, 0.0, np.round(gap / TURN_DEG))


def reads_near_home(read_deg) -> bool:
    """Whether the encoders' own reads (deg) put the plate near home."""
    plate, _ = plate_of({"read_deg": read_deg}, np.zeros(N))
    return near_home(plate)


def plate_of(row: dict, e) -> tuple[np.ndarray | None, str | None]:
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
    """A restore can recover settings. Keep the current verdict on the same encoder reference, or require a new camera check."""
    frame_keys = ("legmap", "sign", "turns", "geom", "geomfit")
    if same_zeros(doc.get("zero"), before.get("zero")) and all(doc.get(key) == before.get(key) for key in frame_keys):
        if "zeros" in before:
            doc["zeros"] = before["zeros"]
        else:
            doc.pop("zeros", None)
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
    if stage is zeros.ZeroTrust.HOME_VERIFIED:
        next_action = None
    else:
        next_action = "cal recalibrate" if m.zeros_injected is None else "cal zeros-clear"
    return {
        "stage": stage,
        "next": next_action,
        "unverified": why is not None,
        "reason": why,
        "injected": m.zeros_injected is not None,
        "legs": doubted_legs(live),
    }


def doubted_legs(live) -> list[int]:
    """The legs the slip guard named in the doubt that holds now, for the page's words (none: trusted, or a doubt of another cause). Every leg
    stays owed whatever this names (`owed`)."""
    doubt = live.session.machine.zeros_unverified
    tripped = None if live.vision is None else live.vision.slip.tripped
    return [] if doubt is None or tripped is None or tripped["why"] not in doubt else list(tripped["legs"])


def _camera_turns(s, read_deg, truth_deg) -> dict[int, int]:
    """The whole turn the camera picks for every leg at a still (rezero.plan with keep_fraction's want, host/calrun/rezero.py): what an
    off-home write would ORIGIN. Against `s.calib.turns` it says whether such a write would change anything at all."""
    from host.calrun import rezero  # lazy: rezero imports this module

    read = np.radians(np.asarray(read_deg, float))
    want = read + turns_off(np.asarray(truth_deg, float) - np.asarray(read_deg, float)) * rezero.TURN
    k_of, _ = rezero.plan(s.calib, read - s.calib.zero_error, want, list(range(N)))
    return k_of


def _already_proved(s, row, truth, e_deg, plate, why, rev, z_rev, voided, epoch0) -> dict | None:
    """An off-home still whose camera whole turns already are the file's: prove them in memory only (no ORIGIN, no rev bump, no churn on
    the gate's refused-path asks), or None when a turn differs (the write path decides). The proof is of the pose still read, so the
    drives must still read it — the same match the write enforces — and the machine must be off or stopped."""
    if any(k != s.calib.turns[i] for i, k in _camera_turns(s, row["read_deg"], truth).items()):
        return None  # (the camera's whole turns pick something the file does not hold: the write decides)
    from host.calrun import rezero  # lazy: rezero imports this module

    try:
        now = rezero.still(s) + s.calib.zero_error
    except ValueError as err:
        return {"ok": False, "rev": z_rev, "msg": f"zero check: {err}"}
    moved = np.abs(np.degrees(now - np.radians(np.asarray(row["read_deg"], float))))
    if not np.all(moved < rezero.WRITE_MATCH_DEG):
        return {
            "ok": False,
            "rev": z_rev,
            "msg": f"zero check: leg(s) {np.flatnonzero(~(moved < rezero.WRITE_MATCH_DEG)).tolist()} moved since the still: nothing proven",
        }
    if (state := s.machine.status().state) not in ("off", "stopped"):
        return {
            "ok": False,
            "rev": rev,
            "msg": f"zero check: the machine is {state}: nothing is proven while on, stop it first",
        }
    s.turns.confirm(range(N))  # (every leg's turn is the camera's now: any turn doubt the wait holds ends)
    if not voided:
        zeros.prove_turns_unless_ended(s.machine, True, epoch0)  # (no write ended it since the still: epoch0 proves)
    return {
        "ok": True,
        "rev": rev,
        "e_deg": e_deg,
        "near": False,
        "wrote": False,
        "msg": (
            "whole turns already written"
            + (" and proven" if not voided else ", unproven")
            + f" from the camera (rev {rev}, nothing written); "
            "the fraction is pending near home: zeros stay doubted"
            + (f" (no plate pose: {why})" if plate is None else "")
            + ("; proof voided: the turns proof ended during this check" if voided else "")
        ),
    }


def _begin(s, z) -> tuple[int | None, dict | None]:
    """The check's start, under the runner's lock a move installs under: the state blocker first (#1690 round 3 — a check queued while off
    that wakes behind an admitted recovery move_home must not void that move's epoch), then the turns proof ended and its epoch read before
    the still (zeros.py's contract). (the epoch, None) when the check runs, (None, the refusal) when it does not: nothing ended, no still."""
    with s.runner.lock:
        if (why_block := check_blocker(s)) is not None:
            return None, {
                "ok": False,
                "rev": z.get("rev"),
                "msg": f"zero check: {why_block}: nothing checked, the turns proof is untouched: "
                "stop it and clear any running move, then ask again",
            }
        # a zero check ends the turns-proven state: an older proof does not stand over zeros being checked (host/rules/zeros.py)
        zeros.end_turns_proven(s.machine)
        return zeros.turns_epoch(s.machine), None


def run(vc) -> dict:
    """The check, on the vision thread: one trusted still taken now. Near home its camera crank for every leg is written as the zeros, trusted by
    the same commit; away from home only the whole turns are written (keep_fraction: the encoder keeps its fraction), the turns are proven in
    memory and the zeros stay doubted, the fraction pending near home (#1690) — or, when the camera's whole turns already are the file's, proven
    in memory only, with no ORIGIN and no rev bump. The still's own quality and its pose decide; no encoder agreement does. The write refuses
    while the machine is `on` (off or stopped, checked again at write time) and when the drives no longer read the still's reads: no check stops
    or brakes a machine, automatic or asked. The machine's state and any installed recovery move are checked before the turns proof is ended,
    under the runner's lock a move installs under: a check that wakes behind an admitted recovery move_home refuses without ending the proof,
    taking a still or writing (host/cal/zerogate.py `check_blocker`). Doubted zeros only: trusted zeros have nothing to check. Never raises."""
    s = vc.live.session
    store = calreads.store(s)
    z = pending(store.read())
    if z is None:
        return {"ok": True, "msg": "no zeros to check"}
    epoch0, refusal = _begin(s, z)
    if refusal is not None:
        return refusal
    rev = store.rev()  # the file as the check began: a change to it during the still is refused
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
    if store.rev() != rev:
        return {
            "ok": False,
            "rev": z.get("rev"),
            "msg": f"the zeros changed since this check (rev {rev}, now {store.rev()}): nothing written",
        }
    voided = zeros.turns_epoch(s.machine) != epoch0  # (an end ran while the still was taken: its proof is void)
    e = np.asarray(row["e_deg"], float)
    truth = np.asarray(row["read_deg"], float) + e
    plate, why = plate_of(row, e)
    near = near_home(plate)
    e_deg = [round(float(x), 3) for x in e]
    if (
        not near
        and (proved := _already_proved(s, row, truth, e_deg, plate, why, rev, z.get("rev"), voided, epoch0)) is not None
    ):
        return proved
    epoch = (
        vc.epoch
    )  # (the Stop count the check was admitted under, visioncal.check_zeros: the write is refused after a Stop)
    return _write(s, vc, row, truth, e_deg, plate, why, rev, z.get("rev"), voided, near, epoch=epoch)


def _write(s, vc, row, truth, e_deg, plate, why, rev, z_rev, voided, near, epoch) -> dict:
    """The check's write from its still, admitted under `epoch` (the caller hands it through, as the write guard requires): near home the
    camera's fraction, trusted by the same commit; away from home whole turns only, proven against the epoch the write published unless an
    end during the still or the write voided it (the run docstring's contract)."""
    from host.calrun import calwrites  # lazy: calwrites -> rezero -> this module

    epoch_before_write = zeros.turns_epoch(
        s.machine
    )  # (captured before the write (#1690 round 3): an external end during it voids the proof — rezero compares and says so)
    try:
        out = calwrites.zero_from_truth(
            s,
            list(range(N)),
            truth.tolist(),
            rev,
            10.0,
            origin_of("zerocheck", verb="zero.check", residual_deg=[round(float(x), 3) for x in e_deg]),
            stops=vc.live.stops,
            epoch=epoch,
            keep_fraction=not near,
            camera=near,
            still_read_deg=row["read_deg"],
            still_at=row.get("at"),
            turns_epoch_before=epoch_before_write,
        )
    except Exception as err:  # noqa: BLE001 (a refusal, a conflict, a link error: said, nothing else is written)
        return {"ok": False, "rev": z_rev, "msg": f"zero check: {err}"}
    s.turns.confirm(range(N))  # (every leg is the camera's turn now: any turn doubt the wait holds ends)
    if near:
        return {
            "ok": True,
            "rev": out["rev"],
            "e_deg": e_deg,
            "near": True,
            "msg": f"zeros written from the camera and trusted (rev {out['rev']})",
        }
    # (the proof is taken against the epoch the write itself published — after its own ORIGIN, publish and keeper-seed ends counted, and
    # against the pre-write capture: an external end during staging voided it in the write (`voided`), an end during the still voided it
    # above; a fresh epoch read here would forgive both)
    voided = voided or bool(out.get("voided"))
    if not voided:
        zeros.prove_turns_unless_ended(s.machine, True, out.get("epoch", zeros.turns_epoch(s.machine)))
    return {
        "ok": True,
        "rev": out["rev"],
        "e_deg": e_deg,
        "near": False,
        "msg": (
            "whole turns written from the camera"
            + (" and proven" if not voided else ", unproven")
            + f" (rev {out['rev']}); "
            "the fraction is pending near home: zeros stay doubted"
            + (f" (no plate pose: {why})" if plate is None else "")
            + ("; proof voided: the turns proof ended during this check" if voided else "")
        ),
    }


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


def adopt_rev(s, doc: dict) -> None:
    """The write moved only the file's rev (its `zeros` block): the session's memory takes it, so the rev a page or CLI read from the file is the
    rev the camera re-zero compares against. Skipped when a publish moved the memory meanwhile (that writer adopted the file's own rev)."""
    # new zeros: what was proven about the old ones stands no more (host/rules/zeros.py)
    zeros.end_turns_proven(s.machine)
    with s.runner.lock:
        if s.calib.rev == doc["rev"] - 1:
            s.calib = _calib.adopt(s.calib, doc, s.calib.zero)
