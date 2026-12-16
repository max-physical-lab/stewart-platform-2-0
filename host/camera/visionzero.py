"""The vision calibration's Calibrate (user 11-30: the Calibrate window's Vision mode calibrates the machine, not only measures it): the legs
the camera sees off by more than its own error bound are re-zeroed to where it sees them (host/calrun/rezero.py, the only re-zero), and the
result is measured again.

Computes what the judge does not: the two-still agreement, which legs to write, and the verify still (the judge gives one still's errors).

    still 1, still 2   two trusted stills (host/camera/visioncal.py one(), each FRAMES frames and a judge; a still the plate's motion spoiled is
                       taken again, up to TRIES times). They must agree: every leg's error within AGREE, and the reads within camnoise.STILL
                       (nothing moved between them). The truth is their mean: q_read + e.
    apply              the legs with |e| ≥ zerocheck.threshold() (the camera model's residual plus one still's noise: the bound the zero check
                       passes a zero by). A smaller offset is inside the model's own error and is reported, not written: two stills at one pose
                       agree however wrong the model is, so writing it puts the model's error into the zero (07:59 REAL, #878: a model a remount
                       had made stale, legs 0–2 rewritten by 0.7–2.0°; the geometric identification corrected those, docs/geometric-identification.md).
                       Re-zeroed to that truth (host/calrun/calwrites.py _zero: off or stopped; an `on` machine is refused, not stopped: the
                       row says off-or-stopped, tests/test_gate_rows.py probes it). Refused too when what turns a read into a crank angle
                       (_frame) was rewritten since the first still; the file's other writes (the slip guard's zeros marker) do not void the
                       stills. Nothing moves: the G474 relabels its frame (ORIGIN) and the file takes the new zero/turns.
    verify             one more still: every written leg within LIMIT (the vision judgement's: one still's worst on the baseline recordings,
                       host/cal/visionlimits.py) and every other within the bound, or the job says which are not.
    off home           stills whose plate is not near home (zerocheck.near_home, the stills' own `plate`) decide whole turns only, on the
                       board or the stickers alike: the legs a half turn or more off (zerocheck.SAFE_DEG) take the whole turn the camera sees and
                       keep their encoder's fraction (rezero keep_fraction), and the verify asks every leg within the half turn. The model's crank
                       error grows off home (#1208, REAL 12-14, board on: legs 0/4/5 −4.1/−3.1/+4.5° at the unpowered rest, z 134, where
                       the same zeros read within 1.2° at home), past threshold() but far under the half turn a whole turn needs. The fraction
                       is written near home only: the board's or the stickers' (stick-1035: the stickers within 0.34° of the board, p95, held out).

Enable is not needed (the user's enable → calibrate → release): ORIGIN moves nothing and wants the cranks still, which an `off` machine
is; and an Enable is refused exactly when this is needed (a whole turn in doubt: host/safety/lastpose.py). Each step is the job's `progress`
(host/camera/visioncal.py snapshot): the page draws it."""

from __future__ import annotations

import math

import numpy as np

from host.calrun import calwrites
from host.calrun.trusted import trusted_still
from host.calrun.zerocheck import SAFE_DEG, near_home, threshold
from host.cal.calstore import origin_of
from host.cal.visionlimits import LIMIT

from ..cal.camnoise import AGREE_DEG, STILL
from host.cal import calhist
from host.calrun.calreads import store

AGREE = AGREE_DEG  # deg: two stills' errors differ by more than 4 sd of a difference (0.9°): the board or plate moved (camnoise.AGREE_DEG)
READS_WAIT = (
    30.0  # s: a waiting session's looks relabel, reboot and read a leg within a few retry periods (turnres.RETRY_S)
)


def calibrate(vc, issuer: tuple = (None, None), epoch: int | None = None) -> dict:
    """The job on the vision thread (vc: host/camera/visioncal.py VisionCal); its result: {ok, msg, legs, before, after, rev}. Never raises.
    `issuer`: (who, client) of the page that asked; the re-zero records it with the camera model it measured the legs by. `epoch`: the Stop
    count the command was admitted under: a Stop since (during the stills, or before the re-zero's commit) stops the job before it writes."""
    try:
        return _run(vc, issuer, epoch)
    except Exception as e:  # noqa: BLE001 (a refusal, a conflict, a link error: said in the result; the machine is as rezero left it)
        return {"ok": False, "msg": f"{type(e).__name__}: {e}" if not isinstance(e, ValueError) else str(e)}


def _run(vc, issuer: tuple, epoch: int | None = None) -> dict:
    s = vc.live.session
    s.turns.rezeroing = True  # (a leg the camera disagrees with, a slipped gear, may be read on its encoder's turn: this job re-zeros it)
    try:
        _wait_reads(vc, s, epoch)
        return _rezero(vc, s, issuer, epoch)
    finally:
        s.turns.rezeroing = False


def _wait_reads(vc, s, epoch: int | None) -> None:
    """Every leg read, which a still needs: a waiting session's legs are relabelled and rebooted by its own looks (host/served/realturn.py)."""
    end = s.clock.now() + READS_WAIT
    while not np.isfinite(q := np.asarray(s.machine.status().q, float)).all():
        _voided(vc, epoch)
        if s.clock.now() > end:
            why = (
                "; ".join(s.turns.refused.values())
                or "no drive answers, or the camera gives no pose (cal vision-live --on)"
            )
            raise ValueError(
                f"legs {np.flatnonzero(~np.isfinite(q)).tolist()} still have no read after {READS_WAIT:g} s: {why}"
            )
        s.clock.sleep(0.2)


def _frame(calib) -> tuple:
    """What turns an encoder read into a crank angle: a change of any of these between the first still and the write voids the truth."""
    return tuple(calib.legmap), tuple(calib.sign), tuple(calib.turns), tuple(calib.zero)


def _stills(vc, s, epoch: int | None) -> tuple[np.ndarray, np.ndarray, bool, bool] | dict:
    """Two stills that agree: (each leg's error, the cranks the camera sees: model deg, either judged on the stickers, both near home), else
    the refusal."""
    frame = _frame(s.calib)
    a = trusted_still(vc, "still 1 of 2")
    _voided(vc, epoch)  # (a Stop during the first still: the job ends here, nothing is written)
    b = trusted_still(vc, "still 2 of 2")
    _voided(vc, epoch)
    ea, eb = np.asarray(a["e_deg"]), np.asarray(b["e_deg"])
    if (d := np.abs(ea - eb)).max() > AGREE:
        return {
            "ok": False,
            "msg": f"the two stills disagree by {d.max():.2f}° (> {AGREE:.2f}°): the plate or the board moved; measure again",
        }
    if (m := np.abs(np.asarray(a["read_deg"]) - np.asarray(b["read_deg"]))).max() > math.degrees(STILL):
        return {
            "ok": False,
            "msg": f"the cranks moved {m.max():.2f}° between the stills: let the platform come to rest",
        }
    if _frame(s.calib) != frame:
        return {"ok": False, "msg": "the calibration's zero or turns were rewritten between the stills: measure again"}
    e = (ea + eb) / 2
    stickers = "stickers" in (a.get("target"), b.get("target"))
    near = near_home(a.get("plate")) and near_home(b.get("plate"))  # (no plate: not near home, whole turns only)
    return (
        e,
        (np.asarray(a["read_deg"]) + np.asarray(b["read_deg"])) / 2 + e,
        stickers,
        near,
    )  # (model crank deg: the calibrated read plus its error)


def _past(e: np.ndarray, bound: float, near: bool = True) -> tuple[list[int], str]:
    """The legs to write (off by `bound` or more), and what to say of those the camera sees off but cannot tell from its own error (off home:
    the fraction is written near home)."""
    legs = [i for i in range(6) if abs(e[i]) >= bound]
    kept = [i for i in range(6) if LIMIT <= abs(e[i]) < bound]
    if not kept:
        return legs, ""
    if not near:
        return (
            legs,
            f"; legs {kept} read {LIMIT}–{bound}° off away from home: whole turns only, the fraction is judged near home (home, calibrate)",
        )
    return (
        legs,
        f"; legs {kept} read {LIMIT}–{bound}° off, inside the camera model's own error: not written (identify the model again)",
    )


def _rezero(vc, s, issuer: tuple, epoch: int | None) -> dict:
    if isinstance(got := _stills(vc, s, epoch), dict):
        return got
    e, truth, stickers, near = got
    by = (
        "stickers" if stickers else "board"
    )  # (what the stills were judged on, and whether near home: host/camera/visioncal.py _proof reads both)
    bound = threshold() if near else SAFE_DEG
    legs, note = _past(e, bound, near)
    before = [round(float(x), 3) for x in e]
    if not legs:
        s.turns.confirm(range(6))  # (the camera agrees with every read, within what it can tell)
        return {
            "ok": True,
            "msg": f"every leg within {bound}°: nothing to calibrate{note}",
            "legs": [],
            "before": before,
            "by": by,
            "near": near,
        }
    if vc.stopping():  # a stop that came during the stills: the re-zero is not written
        return {"ok": False, "msg": "stopped before the re-zero: nothing was written"}
    vc.step("apply", 0, 1)
    # The stills and the re-zero run outside the runner's lock (#230): the machine's checks, the journal and the store write are staged; the
    # publish takes the lock, and the Stop admission (epoch) is checked under it (rezero, through StopAdmission.commit). A Stop during the stage
    # discards the job. The rev passed is the file's now: the slip guard, judging the camera's rows on its own thread, writes its zeros marker
    # while the stills are taken (a leg just relabelled reads a whole turn off), and that write says nothing about the reads.
    out = calwrites.zero_from_truth(
        s,
        legs,
        truth.tolist(),
        s.calib.rev,
        not near,  # (keep_fraction: off home the camera picks the whole turn, the encoder keeps its fraction)
        "vision",
        10.0,
        origin_of("vision", verb="calrun.vision.apply", who=issuer[0], client=issuer[1], model=camera_model(s)),
        stops=vc.live.stops,
        epoch=epoch,
    )
    after = trusted_still(vc, "verify")
    off = [i for i in range(6) if abs(after["e_deg"][i]) >= (LIMIT if i in legs and near else bound)]
    s.turns.confirm(
        [i for i in range(6) if i not in off]
    )  # (the legs the verify still agrees with: any turn doubt the wait holds ends)
    words = f"re-zeroed legs {legs} (rev {out['rev']}, turns {out['turns']})"
    return {
        "ok": not off,
        "legs": legs,
        "before": before,
        "after": [round(float(x), 3) for x in after["e_deg"]],
        "rev": out["rev"],
        "by": by,
        "near": near,
        "msg": words + (f"; legs {off} still off" if off else f"; each now within {LIMIT}°") + note,
    }


def _voided(vc, epoch: int | None) -> None:
    """The job's Stop check before each of its steps: a Stop admitted since the command (`epoch`) cancels the job (ValueError, caught by
    calibrate: the answer says so, nothing is written). The same check every writer makes (RealLive.stops.check)."""
    stops = vc.live.stops
    if stops is not None:
        stops.check(epoch)


def camera_model(session=None) -> dict:
    """The camera model the legs were measured by, named by the store: the rev of the file it is in, and a digest of its sections (lens,
    board, camera). The verify still judges by this model, so a re-zero made by a model that is wrong names that model."""
    doc = store(session).read()
    sections = {k: doc.get(k) for k in ("lens", "board", "camera")}
    return {"rev": doc.get("rev"), "key": calhist.digest(calhist.canonical(sections))[:16]}
