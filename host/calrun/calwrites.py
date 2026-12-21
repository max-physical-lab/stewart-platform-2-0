"""Platform calibration writes. The store checks each revision under its lock and Stop admission guards publication."""

from __future__ import annotations

import time
from collections.abc import Callable

import numpy as np

from host.calrun import rezero, zerocheck
from host.cal import calib as calibio
from host.calrun.calreads import store
from host.cal.calstore import Conflict, origin_of
from host.base.refused import Refused
from host.rules import zeros


def _conflict(e: Conflict) -> Refused:
    if e.kind == "locked":
        return Refused("calibration busy: retry")
    if e.kind == "held":
        return Refused(str(e))
    return Refused(
        f"calibration changed on disk by {e.by or 'another writer'}: this page holds the file as it was, so a change made from it "
        "would overwrite that writer's. Reload the page, then repeat the change"
    )


def _no_file() -> Refused:
    return Refused(
        "no calibration file behind this session (the emulator): calibration writes require the real machine"
    )


def _precheck(stops, epoch: int | None, *, trim: bool = False) -> None:
    """Reject writes voided by Stop before a durable write."""
    if stops is None:
        return
    try:
        stops.precheck(epoch, trim=trim)
    except ValueError as e:
        raise Refused(str(e)) from e


UNDO_TRIES, UNDO_WAIT = 40, 0.25  # an undo waits for the store's lock as a write does (~10 s in all)


def _undo[T](m, what: str, rollback: Callable[[], T]) -> T:
    """The undo of a voided write (#209): a store write of its own, retried while the store's lock is busy. When it cannot be written,
    the file keeps the voided value: the machine is held (Enable refused until the calibration is reloaded) and the answer says so. It never
    answers 'retry': the voided value is on disk, and a retry of the command would stack on it."""
    for k in range(UNDO_TRIES):
        try:
            return rollback()
        except Conflict as e:
            if e.kind == "locked" and k < UNDO_TRIES - 1:
                time.sleep(UNDO_WAIT)
                continue
            m.hold_enable = f"cal_pending: {what} rollback not confirmed ({e})"
            raise Refused(
                f"the {what} failed and its undo could not be written: check the saved revision, Enable is held: reload the calibration"
            ) from e
    raise AssertionError("unreachable")


def legs_of(v) -> list[int]:
    """'all', one leg, a list, or a comma string of legs (0-5)."""
    if v == "all" or v == ["all"]:
        return list(range(6))
    if isinstance(v, int):
        out = [v]
    elif isinstance(v, str):
        out = [int(x) for x in v.replace(" ", "").split(",") if x != ""]
    else:
        out = [int(x) for x in v]
    if not out or any(not 0 <= i < 6 for i in out):
        raise Refused(f"legs {v!r}: 0-5 (or all)")
    return out


def zero_from_truth(
    s,
    legs: list[int],
    truth_deg,
    expect_rev: int | None,
    lock_timeout: float,
    origin: dict | None = None,
    stops=None,
    epoch: int | None = None,
    *,
    camera: bool,
    keep_fraction: bool,
    still_read_deg=None,
    still_at=None,
    turns_epoch_before=None,
) -> dict:
    """Apply a camera's crank truth on session `s`: refused unless off or stopped and at the rev the page saw; `truth_deg` crank deg (model). The
    camera is the absolute authority for the turns it is trusted with: `camera=True` (a near-home still, #1690) writes the whole turns and fractions
    as given and trusts the zeros by the same commit; `camera=False` and `keep_fraction=True` (stills away from home) writes whole turns only, the
    encoder keeps its fraction and the zeros stay doubted (rezero). Both given is refused: no still is trusted with a fraction it keeps. No ask
    here ever stops a held machine: `on` is refused (rezero refuses again at write time, defence in depth). `still_read_deg`: the calibrated crank
    reads paired with the still the truth came from (deg); given, the re-zero verifies the drives still read them at write time and plans from them
    (rezero), refusing when the machine moved since the still, and `still_at` (that still's wall time) is required with it: its age is measured
    against the still-to-write latency budget the match bound assumes (rezero.STILL_WRITE_MAX_S). `turns_epoch_before`: the caller's turns
    epoch before the write — an external end during the write voids its proof in the result (`voided`, with the write's own `epoch` to prove
    against; rezero). The checks and the re-zero run outside the
    runner's lock; the re-zero publishes under it, through the Stop check `epoch`."""
    if camera and keep_fraction:
        raise Refused("a trusted (camera) zero cannot keep the encoder's fraction: name one")
    st = s.machine.status()
    if st.state not in ("off", "stopped"):
        raise Refused(f"the machine is {st.state}: zero it off or stopped")
    if s.calib.rev is None:
        raise _no_file()
    if expect_rev is None:
        raise Refused("camera calibration: expect_rev is needed")
    if expect_rev is not None and expect_rev != s.calib.rev:
        raise Refused(f"calibration rev {s.calib.rev}, the page has {expect_rev}: reload")
    if truth_deg is None or len(truth_deg) != 6:
        raise Refused("camera calibration requires six crank angles")
    truth = np.radians(np.asarray(truth_deg, float))
    try:
        return rezero.rezero(
            s,
            truth,
            legs,
            lock_timeout=lock_timeout,
            origin=origin,
            stops=stops,
            epoch=epoch,
            keep_fraction=keep_fraction,
            camera=camera,
            still_read=None if still_read_deg is None else np.radians(np.asarray(still_read_deg, float)),
            still_at=still_at,
            turns_epoch_before=turns_epoch_before,
        )
    except Conflict as e:
        raise _conflict(e) from e


def restore(live, msg: dict, origin: dict | None = None) -> dict:
    """calrun.restore: the file as it was at `rev`, as a new rev. Only while the machine is off, and at the rev the page saw."""
    if live.session.machine.status().state != "off":
        raise ValueError("restore: the machine is not off (the calibration is written only with the drives off)")
    s = store()
    if int(msg["expect_rev"]) != s.rev():
        raise ValueError(f"calibration rev {s.rev()}, the page has {msg['expect_rev']}: reload")

    def write() -> (
        dict
    ):  # (under the runner's lock: the file's new rev is adopted with the write, so the background trim saves at this rev, #210)
        doc = s.restore(
            int(msg["rev"]),
            "cal:restore",
            f"restore rev {msg['rev']}",
            expect_rev=int(msg["expect_rev"]),
            origin=origin or origin_of("restore", verb="calrun.restore"),
            adjust=zerocheck.after_restore,
        )
        sess = live.session
        new = calibio.adopt(
            sess.calib, doc, sess.calib.zero
        )  # (the running zero stays; the rev and the host keys are the file's)
        m = sess.machine
        # as current's publish: the file's keys and the CONFIG the off G474 is sent, one owner (RtMachine.set_calib, #525; first: it reads the
        # calibration the machine holds to see a whole-turn change)
        if m is not None and hasattr(m, "set_calib"):
            try:
                m.set_calib(new)
            except ValueError:
                # Roll back only our revision. The daemon may already have applied part of it, so its hold stands.
                back = _undo(
                    m,
                    "restore",
                    lambda: s.restore(
                        int(msg["expect_rev"]),
                        "cal:restore",
                        "restore rolled back: calibration not confirmed",
                        expect_rev=doc["rev"],
                        origin=origin or origin_of("restore", verb="calrun.restore"),
                    ),
                )
                sess.calib = calibio.adopt(sess.calib, back, sess.calib.zero)
                raise
        sess.calib = new
        if (
            m is not None and hasattr(m, "zeros_unverified")
        ):  # the restored file's zeros marker is the flags' source (as rezero's own undo): a hub that kept the flags of the marker it replaced refuses Enable on a camera-verified rev until a restart (#586)
            # the restored zeros' doubt: the state ends first (set_calib above ends it too; this write is its own)
            zeros.end_turns_proven(m)
            m.zeros_unverified = zerocheck.flags(doc.get("zeros"))
        return doc

    try:  # (the runner's lock, held across the Stop check and the write: a restore is one critical section, as the other platform writers)
        doc = live.stops.commit(live.admitted_epoch(), live.session.runner.lock, write)
    except (Conflict, KeyError) as e:
        raise ValueError(str(e)) from e
    return {"rev": doc.get("rev")}
