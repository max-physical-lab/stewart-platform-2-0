"""The calibration verbs' handlers on the real machine (the registry: host/served/realcmd.py REAL_HANDLERS), each one verb row's action: a
reply to its page through host/cal/calreads.answer. The reads (`cal`, `cal.status`, …) are calreads'; restore is calwrites' and current is calcurrent's. The other handlers start jobs, recordings and companions that
the calibration verbs start, each its own module (loaded when its verb is asked for)."""

from __future__ import annotations

import logging
from concurrent.futures import Future

from host import jsonlog
from host.session import leasing
from host.calrun import calcurrent, calreads, calwrites, zerostate
from host.cal import calib as _calib
from host.cal.calstore import origin_of
from host.calrun import calrecord
from host.calrun.runfiles import session_of
from host.link.calmodel import CalibrationError

_LOG = logging.getLogger("host.calrun.calhandlers")


def read(live, page, msg: dict) -> None:
    """cal.* (the reads, free): the same file on every machine; the vision ones are the camera companion's (host/camera/visioncal.py)."""
    if str(msg.get("action")).startswith("vision"):
        from host.camera import (
            visioncal,
        )  # the vision calibration: the served machine's companion, host/served/realbuild.py  # lazy: defers aiohttp/numba

        calreads.answer(live, page, msg, visioncal.verb(live, msg))
    elif msg.get("action") == "wiring":
        calreads.answer(live, page, msg, wiring(live))
    else:
        out = calreads.read(msg, kind=None if live.spec is None else live.spec.kind)
        if (
            isinstance(out, dict) and msg.get("action") == "status"
        ):  # (what the drives are booted with: a trial is not in the file)
            from host.camera import visioncal  # lazy: the camera's module (the board's sighting, read-only)

            s = live.session
            out = {
                **out,
                "current_live_ma": list(s.calib.current_ma),
                **calreads.applied_view(out["rev"], s.applied.rev, None if live.spec is None else live.spec.kind),
                "board": visioncal.board_view(live),  # (whether the camera sees the board now: read-only, no lease)
            }
        calreads.answer(live, page, msg, out)


def wiring(live) -> dict:
    """cal wiring (free): the wiring check (host/calrun/wiring.py) of the served machine against the calibration file: reads for a second,
    commands nothing and writes nothing. It blocks for that second, as the CAN poll does (calrecord.can)."""
    from host.calrun import wiring as W  # lazy: the check's module reads the firmware headers

    s = session_of(live)
    try:
        calib = _calib.load()
        rest = W.rest_reference(s.keeper.path, calib) if s.keeper is not None else "this session keeps no last pose"
        lines = W.check(s.machine, calib, s.clock.sleep, rest=rest)
        for x in lines:
            if not x.get(
                "checked", True
            ):  # (said in the log too: a check that did not judge must leave a trace of why)
                jsonlog.event(_LOG, logging.INFO, "wiring_not_judged", f"{x['name']}: {x['value']}")
    except CalibrationError as e:
        lines = [
            W.line(
                "calibration file",
                False,
                str(e).split("\n")[0],
                "a calibration that validates",
                "the file is missing or does not validate: run the bring-up step it names",
            )
        ]
    return {"lines": lines, "ok": W.passed(lines), "complete": W.complete(lines)}


def issuer(live, page) -> tuple[str | None, str]:
    """Who asked: the lease holder's name for this page, and the page (its client id). Recorded on every write the page's verb makes."""
    return leasing.who(live, page), f"page #{page}"


def drive_current(live, page, msg: dict) -> None:
    """calrun.current: the drives' working current (host/calrun/calcurrent.py)."""
    who, client = issuer(live, page)
    org = origin_of("current", verb="calrun.current", who=who, client=client)
    calreads.answer(
        live, page, msg, calcurrent.apply(live, msg, org, epoch=live.admitted_epoch(), page=page)
    )  # (a later Stop voids it)


def vision_check(live, page, msg: dict) -> None:
    """calrun.vision.check: queue the zero check (host/calrun/zerocheck.py run) on the vision thread. Off or stopped only — refused while `on`
    here and again at write time; this verb never enables, moves or stops the machine (no settling: an explicit check held `on` is refused, stop
    it first). Near home the still writes the fraction and trusts the zeros; away from home it writes/proves whole turns only (nothing written
    when they already match), the fraction pending near home. A later Stop voids its write."""
    vc = live.vision
    if vc is None:
        raise ValueError("calrun.vision.check: this machine has no vision calibration (no camera)")
    state = live.session.machine.status().state
    if state not in ("off", "stopped"):
        raise ValueError(f"calrun.vision.check: the machine is {state}: check zeros off or stopped")
    vc.check_zeros(live.admitted_epoch())  # (a later Stop voids its write)
    calreads.answer(live, page, msg, vc.snapshot())


def vision_apply(live, page, msg: dict) -> None:
    """calrun.vision.apply: start the vision calibration's job on its thread (host/camera/visionzero.py); the answer is the snapshot
    (progress). Off or stopped only — refused while `on` here and again at write time; this verb never enables, moves or stops the machine
    (no settling: stop it first). Near home every leg takes the camera's whole turn and fraction, trusted by the same write; away from
    home whole turns only, the fraction pending near home. A later Stop voids its write."""
    from host.camera import visioncal  # lazy: defers aiohttp/numba

    vc = live.vision
    if vc is None:
        raise ValueError("calrun.vision.apply: this machine has no vision calibration (no camera)")
    state = live.session.machine.status().state
    if state not in ("off", "stopped"):
        raise ValueError(f"calrun.vision.apply: the machine is {state}: calibrate off or stopped")
    vc.calibrate(
        *issuer(live, page), epoch=live.admitted_epoch()
    )  # (a Stop admitted after this command cancels the job: visionzero._voided)
    calreads.answer(live, page, msg, visioncal.verb(live, {"action": "vision"}))


def recalibrate(live, page, msg: dict) -> None:
    """calrun.recalibrate: starts the zeros' whole recovery (host/served/recalibrate.py); the answer is the job's view, its end is in the frames."""
    live.recal.start(page, issuer(live, page), live.admitted_epoch())
    calreads.answer(live, page, msg, live.recal.view())


def vision_follow(live, page, msg: dict) -> None:
    """calrun.vision.follow {on}: Live's rows corrected into the legs' zeros as they come (host/camera/visiontrim.py); the answer is the snapshot."""
    from host.camera import visioncal  # lazy: defers aiohttp/numba

    vc = live.vision
    if vc is None:
        raise ValueError("calrun.vision.follow: this machine has no vision calibration (no camera)")
    epoch = (
        live.admitted_epoch()
    )  # (a Stop admitted after this command voids its turning Follow on: StopAdmission.commit)
    who = issuer(live, page)
    if msg["on"]:
        live.stops.follow_on(vc.set_follow, *who, epoch)
    else:
        vc.set_follow(False, *who)  # (turning Follow off is never refused)
    calreads.answer(live, page, msg, visioncal.verb(live, {"action": "vision"}))


def restore(live, page, msg: dict) -> None:
    who, client = issuer(live, page)
    calreads.answer(
        live,
        page,
        msg,
        calwrites.restore(live, msg, origin_of("restore", verb="calrun.restore", who=who, client=client)),
    )


def lens_record(live, page, msg: dict) -> None:
    from host.calrun import caljobs  # camd's calibration requests: the lens record  # lazy: defers aiohttp/numba

    calreads.answer(live, page, msg, caljobs.lens_record(msg))


def adopt(live, page, msg: dict) -> None:
    """calrun.adopt: a measurement the system made, stored by the hub (host/calrun/caladopt.py)."""
    from host.calrun import caladopt  # lazy: the record readers only

    who, client = issuer(live, page)
    said = caladopt.adopt(calreads.store(live.session), str(msg["kind"]), str(msg["name"]), who, client)
    calreads.answer(live, page, msg, {"stored": said})


def job_stop(live, page, msg: dict) -> None:
    """calrun.job.stop: the calibration job (its session), the recalibration (held where it stands) or the lens record under way (camd's
    /stop): what was stopped, as it is now."""
    from host.calrun import caljobs  # lazy: defers aiohttp/numba

    who, client = issuer(live, page)
    live.recal.cancel(f"job stop by {f'{who} ({client})' if who else client}")
    view, report = caljobs.stop()
    calreads.answer(live, page, msg, view)
    if (
        report is not None
    ):  # the one place a stopped job is reported: the same sender a Stop's cancel uses (host/served/realend.py)
        live.end.send_job_stopped(report)


def fit(live, page, msg: dict) -> None:
    from host.calrun import caljobs  # lazy: defers aiohttp/numba

    calreads.answer(live, page, msg, caljobs.fit(str(msg["step"]), str(msg["recs"])))


def step_run(live, page, msg: dict) -> None:
    from host.calrun import (
        caljobs,
    )  # a bring-up step's analysis, as a job: caljobs.step_run  # lazy: defers aiohttp/numba

    calreads.answer(live, page, msg, caljobs.step_run(str(msg["step"]), str(msg["name"])))


def record(hub):
    """calrun.record: the bring-up's recordings (host/calrun/calrecord.py), with the served machine's entries the registry passes in (`hub`)."""

    def handler(live, page, msg: dict) -> None:
        got = calrecord.start(live, page, msg, hub)
        if isinstance(
            got, Future
        ):  # (a collect: the reply is sent when the tape has been read, off the command thread)
            calreads.answer_later(live, page, msg, got)
        else:
            calreads.answer(live, page, msg, got)

    return handler


def tilt_watch(live, page, msg: dict) -> None:
    from host.calrun import (
        tiltwatch,
    )  # the IMU tilt watch's arming; the watcher is the platform rig's companion  # lazy: defers scipy

    calreads.answer(live, page, msg, tiltwatch.verb(live, msg))


def zeros_inject(live, page, msg: dict) -> None:
    """calrun.zeros.inject {legs?, reason?}: the zeros doubted by injection (host/calrun/zerostate.py); the answer is what Enable says now."""
    legs = tuple(calwrites.legs_of(msg["legs"])) if msg.get("legs") is not None else ()
    calreads.answer(live, page, msg, zerostate.inject(live.session, msg.get("reason") or "", legs))


def zeros_clear(live, page, msg: dict) -> None:
    """calrun.zeros.clear: lifts an injected zeros doubt and nothing else (host/calrun/zerostate.py)."""
    calreads.answer(live, page, msg, zerostate.clear(live.session))


def dismiss(live, page, msg: dict) -> None:
    """calrun.dismiss: the rotation alarm lifted on the operator's word (host/safety/lastpose.py Keeper.dismiss); the answer names what was lifted."""
    keeper = live.session.keeper
    if keeper is None:
        raise ValueError("no warning to dismiss")
    who, client = issuer(live, page)
    calreads.answer(live, page, msg, {"dismissed": keeper.dismiss(who or client)})


# the registry's rows (name -> handler) for the calibration verbs, read by host/served/realcmd.py REAL_HANDLERS
REAL = {
    "cal": read,
    "calrun.current": drive_current,
    "calrun.restore": restore,
    "calrun.adopt": adopt,
    "calrun.vision.check": vision_check,
    "calrun.vision.apply": vision_apply,
    "calrun.recalibrate": recalibrate,
    "calrun.zeros.inject": zeros_inject,
    "calrun.zeros.clear": zeros_clear,
    "calrun.dismiss": dismiss,
    "calrun.vision.follow": vision_follow,
    "calrun.lens.record": lens_record,
    "calrun.fit": fit,
    "calrun.job.stop": job_stop,
    "calrun.step.run": step_run,
    "calrun.tilt.watch": tilt_watch,
    "cal.vision": read,
    "cal.vision.live": read,
    "cal.vision.measure": read,
    "cal.vision.still": read,
}
