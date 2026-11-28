"""Re-zeroing cranks: tell the machine what a leg truly is, in whatever state it is in, in a moment.

A crank's angle is a whole number of 22.5° turns (the motor's turn, through the 1:16 belt) plus a fraction. The encoder
gives the fraction; the whole turn is a guess the boot takes from the calibration (`turns`), right only for a leg that
stands where it stood when the calibration was made. A leg moved a turn or more while the G474 was off reads wrong by whole
turns, and so does one calibrated by eye. The operator (or a fixture: "the cranks are vertical") knows what the leg truly is.

    plan(calib, q, truth, legs)      the calibration that makes `legs` read `truth`: the whole turns k (the G474's ORIGIN) and
                                     the fraction that is left, the host's `zero` (|zero| < half a turn)
    rezero(session, truth, legs)     check the machine is still, apply ORIGIN, check the leg now reads what it was told, save
                                     (`keep_fraction`: `truth` only picks the whole turn; the calibrated fraction of a turn stays)

Nothing moves and nothing is written to a drive: the G474 relabels its frame (host/wire.py ORIGIN); a drive keeps holding
where it is. Allowed while `off` or `stopped`; a machine that is `on` is stopped first (braked and holding, the same hold),
and is left stopped: Enable resumes where it stands, in the new frame.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import replace

import numpy as np

from . import calib as _calib
from .calib import TURN, Calib  # (one crank turn, the motor's through the 1:16 belt: host/calib.py has the one definition)
from .wire import N

STILL = math.radians(0.05)  # a leg that moved more than this while it was watched is not at rest: no zero is taken from it
TOLERANCE = math.radians(1.0)  # after ORIGIN a leg reads its truth within this, or something is wrong (a wrong turn is 22.5°)


def plan(calib: Calib, q, truth, legs) -> tuple[dict[int, int], Calib]:
    """(`turns`: leg -> whole turn for ORIGIN, the calibration that holds it) such that each of `legs`, read as `q`, would read `truth`
    (crank rad, the angle it truly stands at). q is the G474's reading; the nearest whole turn is taken, and the fraction left is the zero."""
    q, truth = np.asarray(q, float), np.asarray(truth, float)
    turns, zero, k_of = list(calib.turns), list(calib.zero), {}
    for i in legs:
        if not (math.isfinite(q[i]) and math.isfinite(truth[i])):
            raise ValueError(f"leg {i}: no angle to zero from ({q[i]!r} read, {truth[i]!r} wanted)")
        shift = round(float(truth[i] - q[i]) / TURN)  # whole turns the frame is off, the nearest: what is left is the least zero error
        frame = q[i] + shift * TURN  # what the G474 will read
        k_of[i] = math.floor(frame / TURN)  # its whole turn, ORIGIN's number (the G474 keeps the fraction it reads)
        turns[i], zero[i] = k_of[i], float(truth[i] - frame)
    new = replace(calib, turns=tuple(turns), zero=tuple(zero))
    _calib.validate(new.to_json())
    return k_of, new


def _still(session, seconds: float = 0.3) -> np.ndarray:
    a = session.machine.status().q.copy()
    session.clock.sleep(seconds)
    b = session.machine.status().q.copy()
    moved = np.abs(b - a)
    if not np.all(moved < STILL):  # (NaN: a leg with no angle: no)
        raise ValueError(f"legs {np.flatnonzero(~(moved < STILL)).tolist()} are moving or unknown: a zero is taken at rest")
    return b


def rezero(session, truth, legs: Iterable[int] = range(N), path=None, keep_fraction: bool = False, lock_timeout: float = 10.0) -> dict:
    """Make each of `legs` read `truth[i]` (crank rad, true angle). ValueError: refused or not at rest; the machine, then, is as it was
    (a leg that reads wrong after ORIGIN is asked again, three times). Returns {"legs", "turns", "zero", "read"}: what was set, and what each leg reads now.
    `lock_timeout`: the control thread passes 0.05 (its tick must not wait on the calibration lock). CalibrationError after ORIGIN: the G474 holds
    the new frame but the file could not be written (another writer, the lock, the disk): the session keeps the new frame, the file the old one."""
    legs = sorted(set(int(i) for i in legs))
    if not legs or any(not 0 <= i < N for i in legs):
        raise ValueError(f"rezero: legs within 0-{N - 1}, got {legs!r}")
    truth = np.asarray(truth, float)
    m = session.machine
    state = m.status().state
    if state == "on":
        try:
            m.power("stop")
        except ValueError:  # (somebody stopped it a moment ago: the status read here was older)
            pass
        for _ in range(100):
            session.clock.sleep(0.02)
            if m.status().state == "stopped":
                break
    state = m.status().state
    if state not in ("off", "stopped"):
        raise ValueError(f"rezero: not while {state} (off or stopped)")
    for _ in range(3):
        q = _still(session)
        want = truth
        if keep_fraction:  # the nearest whole turn from the truth, the leg's own calibrated fraction kept (a truth good to a few degrees is no better than the zero)
            have = q + m.calib.zero_error
            want = have + np.round((truth - have) / TURN) * TURN
        k_of, new = plan(m.calib, q, want, legs)
        m.origin(k_of)
        session.clock.sleep(0.1)  # the next STATUS carries the relabelled q
        read = m.status().q + new.zero_error
        miss = np.abs(read - want)[legs]
        if np.all(miss < TOLERANCE):
            err = None
            try:
                new = _calib.write_host(new, ("turns", "zero"), "host:rezero", f"rezero legs {legs}", path, lock_timeout=lock_timeout,
                                        geom=getattr(session, "geom", None))  # (-> new, at the file's new rev; stamped with the session's geometry)
            except Exception as e:  # (ORIGIN is done: the session must believe what the G474 holds, whatever happened to the file)
                err = e
            session.calib = m.calib = new
            with session.runner.lock:
                session.host.cal = new.zero_error if np.abs(new.zero_error).max() > 0 else None
            if err is not None:
                raise _calib.CalibrationError(f"rezero: ORIGIN applied to the G474 but the calibration file was NOT saved ({err}): reconcile") from err
            return {"legs": legs, "turns": {i: new.turns[i] for i in legs}, "zero": {i: new.zero[i] for i in legs}, "read": read[legs]}
    raise ValueError(f"rezero: legs read {np.degrees(miss).round(2).tolist()}° off after three tries: not saved")
