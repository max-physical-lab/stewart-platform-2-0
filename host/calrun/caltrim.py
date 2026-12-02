"""calrun.trim on the platform rig: an incremental correction of one leg's zero, taken in whatever the machine is doing (user 11-30: off,
on, a move, Stream, Balance, Auto; a correction is a repair, so it never waits for the machine and never refuses for its state).

The increment goes into the host's calibrated zero error at once (`host.cal`, crank rad, under the tick's lock); the host ramps its trim
there on its own ticks at host/rules/level.py RAMP (host/session/host.py _retrim: in every mode it is taken, except after a Stop: a Stop
freezes the trim where it is until a drive starts, and a trim a Stop has voided is refused here), so the leg moves by it smoothly under
whatever the mode sends. A Stop holds everything, so no increment moves a held machine. Increments compose: each is added to what is there, so presses, a vision loop's corrections
and a press during one of them all add up (a lost step is only one increment less: the next one goes on from where the leg is).

The file follows on a thread of its own: each write takes the running zero as it is when it runs (`host.cal`, the session's: every zero
writer on this hub — re-zero, zero apply, restore, trims — keeps it current), retried while the store is busy. Not an increment on the
file's own zero: a restart runs the file's `zero` and only reports `trim_pending`, so an increment on a pending one stacked on what no
session ran (11-30, real machine: leg 1's −18° knock written twice, −44.5°). Beyond MAX_ZERO the file keeps its last zero in range and
`trim_pending` holds the running six (host/calrun/calwrites.py save_zero's rule). Without a file (the emulator) the trim is the host's only.
"""

from __future__ import annotations

import contextlib
import queue
import threading
import time

import numpy as np

from host.cal import calhist
from host.cal import calib as _calib
from host.cal.calstore import LOCK_WAIT_S, CalStore, Conflict, origin_of

RETRY_S, RETRIES = 0.2, 50  # the store busy (its lock taken): try again, for up to ~10 s
_jobs: queue.Queue = queue.Queue()
_worker: threading.Thread | None = None
_start = threading.Lock()


def trim(live, leg: int, deg: float, origin: dict | None = None, check=None) -> str:
    """Leg `leg` moves by `deg` crank degrees: its zero by −deg (the host sends q − zero), now in memory, then in the file. `origin`
    (origin_of) is who asked for it: the page's trim, or the vision follow's loop. `check` (under the runner's lock, before the zero is
    changed) refuses an increment a Stop has voided (the caller's admitted epoch: calwrites, visiontrim)."""
    if not (0 <= leg < 6 and np.isfinite(deg) and deg != 0):
        raise ValueError("trim: a leg (0-5) and a step in degrees (not 0)")
    s = live.session
    dz = -np.radians(deg)
    with s.runner.lock, _admission(live):  # lock order: the runner's, then the admission lock (a Stop's admission takes only that one)
        if check is not None:
            check()  # (a Stop since the caller was admitted: the zero stays as it is)
        cal = np.zeros(6) if s.host.cal is None else np.asarray(s.host.cal, float).copy()
        cal[leg] += dz
        s.host.cal = cal  # the check and this write are one step against a Stop's admission (round 7 P3): it lands before the check or after this
    if s.calib.rev is None:
        return f"leg {leg} {deg:+g}° (this session only: no calibration file behind it)"
    post_job((s, f"trim leg {leg} {deg:+g}", origin or origin_of("trim", verb="calrun.trim")))
    return f"leg {leg} {deg:+g}°"


def _admission(live):
    """The admission lock a Stop's admission holds (RealLive._stops); a test's stub without one takes none."""
    stops = getattr(live, "stops", None)
    return contextlib.nullcontext() if stops is None else stops.lock


def post_job(job) -> None:
    global _worker
    with _start:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_drain, name="caltrim", daemon=True)
            _worker.start()
    _jobs.put(job)


def _drain() -> None:
    while True:
        s, reason, origin = _jobs.get()
        try:
            _save(s, reason, origin)
        except Exception as e:  # noqa: BLE001 a write that failed for good is said in the log; the host's trim stays (it is the machine's)
            if s.log is not None:  # (a session without a log is a test's stub: the failure still ends this job, never the thread)
                s.log.add("trim_not_saved", reason=reason, error=repr(e))
        finally:
            _jobs.task_done()


def _save(s, reason: str, origin: dict) -> None:
    """The running zero (host.cal, read now: the presses since are in it) as the file's; beyond MAX_ZERO into trim_pending."""
    with s.runner.lock:
        cal = None if s.host.cal is None else [float(z) for z in s.host.cal]
    if cal is None:  # (the host dropped its calibration: no closed pose; nothing of it to keep)
        raise ValueError("no running zero: the host dropped its calibration")
    path, geom = _calib.default_path(), s.geom
    put = _calib.trim_put(cal, calhist.now())
    for k in range(RETRIES):
        try:
            doc = CalStore(path, geom, lock_timeout=LOCK_WAIT_S).update("host:trim", reason, put, origin=origin)
            break
        except Conflict as e:
            if e.kind != "locked" or k == RETRIES - 1:
                raise
            time.sleep(RETRY_S)
    # memory's file view at the new rev: the running zero (the host's own trim is not touched: it holds this and maybe later presses)
    s.calib = _calib.adopt(s.calib, doc, cal)
    m = s.machine
    if m is not None and hasattr(m, "calib"):
        m.calib = s.calib


def flush(timeout: float = 10.0) -> None:
    """Wait until every press so far is in the file (tests; a session that closes)."""
    end = time.monotonic() + timeout
    while _jobs.unfinished_tasks and time.monotonic() < end:
        time.sleep(0.01)
