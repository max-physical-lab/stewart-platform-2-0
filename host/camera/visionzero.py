"""The vision calibration's Calibrate (user 11-30: the Calibrate window's Vision mode calibrates the machine, not only measures it): the legs
the camera sees off by LIMIT or more are re-zeroed to where it sees them (host/calrun/rezero.py, the only re-zero), and the result is measured again.

Computes what the judge does not: the two-still agreement, the re-zero of the legs past LIMIT, and the verify still (the judge gives one still's errors).

    still 1, still 2   two trusted stills (host/camera/visioncal.py one(), each FRAMES frames and a judge; a still the plate's motion spoiled is
                       taken again, up to TRIES times). They must agree: every leg's error within AGREE, and the reads within camnoise.STILL
                       (nothing moved between them). The truth is their mean: q_read + e.
    apply              the legs with |e| ≥ LIMIT (the skip rule's: one still's worst on the baseline recordings, host/cal/skiprule.py), re-zeroed
                       to that truth (host/calrun/calwrites.py _zero: off or stopped; an `on` machine is refused, not stopped: the row says
                       off-or-stopped, tests/test_gate_rows.py probes it). Refused too when what turns a read into a crank angle (_frame) was
                       rewritten since the first still; the file's other writes (the slip guard's zeros marker) do not void the stills.
                       Nothing moves: the G474 relabels its frame (ORIGIN) and the file takes the new zero/turns.
    verify             one more still: every leg within LIMIT, or the job says which are not.

Enable is not needed (the user's enable → calibrate → release): ORIGIN moves nothing and wants the cranks still, which an `off` machine
is; and an Enable is refused exactly when this is needed (a whole turn in doubt: host/safety/lastpose.py). Each step is the job's `progress`
(host/camera/visioncal.py snapshot): the page draws it."""

from __future__ import annotations

import math

import numpy as np

from host.calrun import calwrites
from host.calrun.trusted import trusted_still
from host.cal.calstore import origin_of
from host.cal.skiprule import LIMIT

from ..cal.camnoise import AGREE_DEG, STILL
from host.cal import calhist
from host.calrun.calreads import store

AGREE = AGREE_DEG  # deg: two stills' errors differ by more than 4 sd of a difference (0.9°): the board or plate moved (camnoise.AGREE_DEG)
READS_WAIT = 30.0  # s: a waiting session's looks relabel, reboot and read a leg within a few retry periods (turnres.RETRY_S)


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
            why = "; ".join(s.turns.refused.values()) or "no drive answers, or the camera gives no pose (cal vision-live --on)"
            raise ValueError(f"legs {np.flatnonzero(~np.isfinite(q)).tolist()} still have no read after {READS_WAIT:g} s: {why}")
        s.clock.sleep(0.2)


def _frame(calib) -> tuple:
    """What turns an encoder read into a crank angle: a change of any of these between the first still and the write voids the truth."""
    return tuple(calib.legmap), tuple(calib.sign), tuple(calib.turns), tuple(calib.zero)


def _rezero(vc, s, issuer: tuple, epoch: int | None) -> dict:
    frame = _frame(s.calib)
    a = trusted_still(vc, "still 1 of 2")
    _voided(vc, epoch)  # (a Stop during the first still: the job ends here, nothing is written)
    b = trusted_still(vc, "still 2 of 2")
    _voided(vc, epoch)
    ea, eb = np.asarray(a["e_deg"]), np.asarray(b["e_deg"])
    if (d := np.abs(ea - eb)).max() > AGREE:
        return {"ok": False, "msg": f"the two stills disagree by {d.max():.2f}° (> {AGREE:.2f}°): the plate or the board moved; measure again"}
    if (m := np.abs(np.asarray(a["read_deg"]) - np.asarray(b["read_deg"]))).max() > math.degrees(STILL):
        return {"ok": False, "msg": f"the cranks moved {m.max():.2f}° between the stills: let the platform come to rest"}
    if _frame(s.calib) != frame:
        return {"ok": False, "msg": "the calibration's zero or turns were rewritten between the stills: measure again"}
    e = (ea + eb) / 2
    legs = [i for i in range(6) if abs(e[i]) >= LIMIT]
    before = [round(float(x), 3) for x in e]
    if not legs:
        s.turns.confirm(range(6))  # (the camera agrees with every read)
        return {"ok": True, "msg": f"every leg within {LIMIT}°: nothing to calibrate", "legs": [], "before": before}
    truth = (np.asarray(a["read_deg"]) + np.asarray(b["read_deg"])) / 2 + e  # (model crank deg: the calibrated read plus its error)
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
        False,
        "vision",
        10.0,
        origin_of("vision", verb="calrun.vision.apply", who=issuer[0], client=issuer[1], model=camera_model(s)),
        stops=vc.live.stops,
        epoch=epoch,
    )
    after = trusted_still(vc, "verify")
    off = [i for i in range(6) if abs(after["e_deg"][i]) >= LIMIT]
    s.turns.confirm([i for i in range(6) if i not in off])  # (the legs the verify still agrees with: any turn doubt the wait holds ends)
    words = f"re-zeroed legs {legs} (rev {out['rev']}, turns {out['turns']})"
    return {
        "ok": not off,
        "legs": legs,
        "before": before,
        "after": [round(float(x), 3) for x in after["e_deg"]],
        "rev": out["rev"],
        "msg": words + (f"; legs {off} still off by {LIMIT}° or more" if off else f"; every leg now within {LIMIT}°"),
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
