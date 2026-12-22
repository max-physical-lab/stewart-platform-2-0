"""The vision calibration's Calibrate (user 11-30: the Calibrate window's Vision mode calibrates the machine, not only measures it). The camera is the
absolute authority for every leg's crank angle it is trusted with: two trusted stills of the plate at rest that agree with each other give the
camera's crank for all six legs, and the apply writes all six legs to it (host/calrun/rezero.py, the only re-zero). Where the stills stand decides
what is trusted (#1690): near home the apply writes the fractions and the zeros are trusted by the same commit; away from home the camera's crank
carries degrees of pose-dependent model error, so the apply writes whole turns only (keep_fraction, camera=False: the encoder keeps its fraction,
and its turn unless the camera is past zerocheck.OFF_HOME_DEG off it) and the zeros stay doubted, the fraction pending near home — unless the write kept the
zeros and whole turns already there, when their trusted verdict stands and the answer says so from the machine's flags. No encoder agreement gates it:
the reads give only the offset at that instant, and that offset (the residual) is recorded with the zero. The re-zero's own preconditions stand: the
legs at rest for ORIGIN, and each reading the camera's angle back after it (host/calrun/rezero.py).

    still 1, still 2   two trusted stills (host/camera/visioncal.py one(): quality only, rms px and the corners). Each one is a plate at rest in the
                       camera (host/cal/stills.py: the corners hold still). They must agree with each other: every leg's camera crank within AGREE
                       (camnoise.AGREE_DEG, four sd of a camera-vs-camera difference). The camera's crank is their mean: read + e. Near home is
                       both stills' plate within NEAR_HOME_RHO of home (host/calrun/zerocheck.py near_home; no plate: not near home).
    apply              all six legs at the file's rev, `camera=near`, `keep_fraction=not near`, with the stills' mean paired reads
                       (`still_read_deg`: the write refuses while `on`, and when the drives no longer read them, host/calrun/rezero.py). Refused
                       when the stills disagree, are not finite, a Stop came since the ask, or what turns a read into a crank angle (_frame) was
                       rewritten since the first still. The residual e (camera minus encoder, per leg) goes into the zero's record.

Enable is not needed (the user's enable → calibrate → release): ORIGIN moves nothing and wants the cranks still, which an `off` machine
is. Each step is the job's `progress` (host/camera/visioncal.py snapshot): the page draws it."""

from __future__ import annotations

import numpy as np

from host.calrun import calwrites
from host.calrun.trusted import trusted_still
from host.calrun.zerocheck import near_home, reads_near_home
from host.cal.calstore import origin_of
from host.cal import calhist
from host.calrun.calreads import store

from ..cal.camnoise import AGREE_DEG

AGREE = AGREE_DEG  # deg: two stills' camera cranks differ by more than four sd of a difference (camnoise.AGREE_DEG): the board or plate moved
READS_WAIT = (
    30.0  # s: a waiting session's looks relabel, reboot and read a leg within a few retry periods (turnres.RETRY_S)
)


def calibrate(vc, issuer: tuple = (None, None), epoch: int | None = None) -> dict:
    """The job on the vision thread (vc: host/camera/visioncal.py VisionCal); its result: {ok, msg, legs, residual_deg, turns, rev, near}. Never raises.
    `issuer`: (who, client) of the page that asked; the re-zero records it with the camera model it measured the legs by. `epoch`: the Stop
    count the command was admitted under: a Stop since (during the stills, or before the re-zero's commit) stops the job before it writes."""
    try:
        return _run(vc, issuer, epoch)
    except Exception as e:  # noqa: BLE001 (a refusal, a conflict, a link error: said in the result; the machine is as rezero left it)
        return {"ok": False, "msg": f"{type(e).__name__}: {e}" if not isinstance(e, ValueError) else str(e)}


def _run(vc, issuer: tuple, epoch: int | None = None) -> dict:
    s = vc.live.session
    _wait_reads(vc, s, epoch)
    return _rezero(vc, s, issuer, epoch)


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


def _stills(
    vc, s, epoch: int | None
) -> tuple[np.ndarray, np.ndarray, str, bool, bool, np.ndarray, float | None] | dict:
    """Two stills whose camera cranks agree: (each leg's residual e (deg), the camera's crank for each leg (model deg), what the stills were judged
    on, whether both stills' plate is near home, the stills' mean paired reads (deg), the oldest still's time (wall s; ages the write,
    host/calrun/rezero.py STILL_WRITE_MAX_S)), else the refusal."""
    frame = _frame(s.calib)
    a = trusted_still(vc, "still 1 of 2")
    _voided(vc, epoch)  # (a Stop during the first still: the job ends here, nothing is written)
    b = trusted_still(vc, "still 2 of 2")
    _voided(vc, epoch)
    ca = np.asarray(a["read_deg"]) + np.asarray(a["e_deg"])
    cb = np.asarray(b["read_deg"]) + np.asarray(b["e_deg"])
    d = np.abs(ca - cb)
    if not np.isfinite(
        d
    ).all():  # (a NaN difference compares False against AGREE: it must refuse here, not at the apply)
        return {
            "ok": False,
            "msg": f"leg(s) {np.flatnonzero(~np.isfinite(d)).tolist()} have no finite camera crank in a still: measure again",
        }
    if d.max() > AGREE:
        return {
            "ok": False,
            "msg": f"the two stills' camera cranks disagree by {d.max():.2f}° (> {AGREE:.2f}°): the plate or the board moved; measure again",
        }
    if _frame(s.calib) != frame:
        return {"ok": False, "msg": "the calibration's zero or turns were rewritten between the stills: measure again"}
    e = (np.asarray(a["e_deg"]) + np.asarray(b["e_deg"])) / 2
    stickers = "stickers" in (a.get("target"), b.get("target"))
    plates = a.get("plate"), b.get("plate")
    near = all(near_home(p) for p in plates)  # (no plate: not near home, whole turns only)
    read = (np.asarray(a["read_deg"], float) + np.asarray(b["read_deg"], float)) / 2
    # The encoders say home and the camera says elsewhere: the encoders' fractions are the ones off. The camera's are written, still doubted, so
    # the next move home ends nearer and a still there trusts them.
    coarse = not near and None not in plates and reads_near_home(read)
    known = [float(t) for t in (a.get("at"), b.get("at")) if t is not None]
    still_at = min(known) if len(known) == 2 else None  # (the oldest still ages the write: its reads are the stalest)
    return e, (ca + cb) / 2, "stickers" if stickers else "board", near, coarse, read, still_at


def _rezero(vc, s, issuer: tuple, epoch: int | None) -> dict:
    if isinstance(got := _stills(vc, s, epoch), dict):
        return got
    e, truth, judged_by, near, coarse, read, still_at = got
    residual = [round(float(x), 3) for x in e]
    if vc.stopping():  # a stop that came during the stills: the re-zero is not written
        return {"ok": False, "msg": "stopped before the re-zero: nothing was written"}
    vc.step("apply", 0, 1)
    # The stills and the re-zero run outside the runner's lock (#230): the machine's checks, the journal and the store write are staged; the
    # publish takes the lock, and the Stop admission (epoch) is checked under it (rezero, through StopAdmission.commit). A Stop during the stage
    # discards the job. The rev passed is the file's now: the slip guard, judging the camera's rows on its own thread, writes its zeros marker
    # while the stills are taken, and that write says nothing about the reads.
    out = calwrites.zero_from_truth(
        s,
        list(range(6)),
        truth.tolist(),
        s.calib.rev,
        10.0,
        origin_of(
            "vision",
            verb="calrun.vision.apply",
            who=issuer[0],
            client=issuer[1],
            model=camera_model(s),
            residual_deg=residual,
            judged_by=judged_by,
        ),
        stops=vc.live.stops,
        epoch=epoch,
        keep_fraction=not near and not coarse,
        camera=near,
        still_read_deg=read.tolist(),
        still_at=still_at,
    )
    s.turns.confirm(range(6))  # (every leg's whole turn is the camera's now: any turn doubt the wait holds ends)
    what = "all six legs" if near or coarse else "all six legs' whole turns"
    words = f"re-zeroed {what} from the camera (rev {out['rev']}, turns {out['turns']}, judged on the {judged_by})"
    # (what the commit left, said from the machine's flags: an off-home write that kept the zeros and whole turns already there leaves a
    # trusted verdict trusted (#1690 round 3) — `near` alone would call those zeros doubted while the machine reads trusted)
    trusted = near or s.machine.zeros_unverified is None
    if near:
        tail = "; zeros trusted"
    elif trusted:
        tail = "; the zeros stay trusted (same zeros and whole turns: the verdict stands)"
    else:
        tail = "; the fraction is pending near home: zeros stay doubted"
    return {
        "ok": True,
        "legs": list(range(6)),
        "residual_deg": residual,
        "by": judged_by,
        "near": near,
        "trusted": trusted,
        "rev": out["rev"],
        "turns": out["turns"],
        "msg": words + tail,
    }


def _voided(vc, epoch: int | None) -> None:
    """The job's Stop check before each of its steps: a Stop admitted since the command (`epoch`) cancels the job (ValueError, caught by
    calibrate: the answer says so, nothing is written). The same check every writer makes (RealLive.stops.check)."""
    stops = vc.live.stops
    if stops is not None:
        stops.check(epoch)


def camera_model(session=None) -> dict:
    """The camera model the legs were measured by, named by the store: the rev of the file it is in, and a digest of its sections (lens,
    board, camera). The apply names that model, so a re-zero made by a model that is wrong names that model."""
    doc = store(session).read()
    sections = {k: doc.get(k) for k in ("lens", "board", "camera")}
    return {"rev": doc.get("rev"), "key": calhist.digest(calhist.canonical(sections))[:16]}
