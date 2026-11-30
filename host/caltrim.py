"""calrun.trim on the platform rig: an incremental correction of one leg's zero, taken in whatever the machine is doing (user 11-30: off,
on, a move, Stream, Balance, Auto; a correction is a repair, so it never waits for the machine and never refuses for its state).

The increment goes into the host's calibrated zero error at once (`host.cal`, crank rad, under the tick's lock); the host ramps its trim
there on its own ticks at host/level.py RAMP (host/host.py _retrim: in every mode, taken at once when nothing is driven), so the leg moves
by it smoothly under whatever the mode sends. Increments compose: each is added to what is there, so presses, a vision loop's corrections
and a press during one of them all add up (a lost step is only one increment less: the next one goes on from where the leg is).

The file follows on a thread of its own: the same increment added to the file's zero as it is then (no rev guard: an increment is valid
on any rev), retried while the store is busy, in the order the presses came. Beyond MAX_ZERO the file keeps its last zero in range and
`trim_pending` holds the trimmed six (host/calwrites.py _save_zero's rule). Without a file (the emulator) the trim is the host's only.
"""

from __future__ import annotations

import queue
import threading
import time
from dataclasses import replace

import numpy as np

from host import calhist
from host import calib as _calib
from host.calstore import CalStore, Conflict

RETRY_S, RETRIES = 0.2, 50  # the store busy (its lock taken): try again, for up to ~10 s
_jobs: queue.Queue = queue.Queue()
_worker: threading.Thread | None = None
_start = threading.Lock()


def trim(live, leg: int, deg: float) -> str:
    """Leg `leg` moves by `deg` crank degrees: its zero by −deg (the host sends q − zero), now in memory, then in the file."""
    if not (0 <= leg < 6 and np.isfinite(deg) and deg != 0):
        raise ValueError("trim: a leg (0-5) and a step in degrees (not 0)")
    s = live.session
    dz = -np.radians(deg)
    with s.runner.lock:
        cal = np.zeros(6) if s.host.cal is None else np.asarray(s.host.cal, float).copy()
        cal[leg] += dz
        s.host.cal = cal
    if s.calib.rev is None:
        return f"leg {leg} {deg:+g}° (this session only: no calibration file behind it)"
    _post((s, leg, dz, f"trim leg {leg} {deg:+g}"))
    return f"leg {leg} {deg:+g}°"


def _post(job) -> None:
    global _worker
    with _start:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_drain, name="caltrim", daemon=True)
            _worker.start()
    _jobs.put(job)


def _drain() -> None:
    while True:
        s, leg, dz, reason = _jobs.get()
        try:
            _save(s, leg, dz, reason)
        except Exception as e:  # a write that failed for good is said in the log; the host's trim stays (it is the machine's)
            log = getattr(s, "log", None)
            if log is not None:
                log("trim not saved", leg, repr(e))
        finally:
            _jobs.task_done()


def _save(s, leg: int, dz: float, reason: str) -> None:
    """The increment added to the file's zero as it is now (trim_pending's six if one is pending); beyond MAX_ZERO into trim_pending."""
    path, geom = _calib.default_path(), getattr(s, "geom", None)
    at = calhist.now()
    holder = {}

    def put(doc: dict) -> None:
        tp = doc.get("trim_pending")
        zero = list(tp["zero"]) if tp and "zero" in tp else list(doc["zero"])
        zero[leg] += dz
        out = [j for j, z in enumerate(zero) if abs(z) > _calib.MAX_ZERO]
        if out:
            doc["trim_pending"] = {"zero": zero, "legs": out, "at": at, "base_rev": doc.get("rev")}
        else:
            doc["zero"] = zero
            doc.pop("trim_pending", None)
        holder["zero"] = tuple(float(z) for z in zero)

    for k in range(RETRIES):
        try:
            doc = CalStore(path, geom, lock_timeout=0.05).update("host:trim", reason, put)
            break
        except Conflict as e:
            if e.kind != "locked" or k == RETRIES - 1:
                raise
            time.sleep(RETRY_S)
    # memory's file view at the new rev (the host's own trim is not touched: it already holds this increment and maybe later ones)
    s.calib = replace(s.calib, legmap=tuple(doc["legmap"]), sign=tuple(doc["sign"]), turns=tuple(doc["turns"]), zero=holder["zero"],
                      current_ma=tuple(doc.get("current_ma", s.calib.current_ma)), rev=doc["rev"])
    m = getattr(s, "machine", None)
    if m is not None and hasattr(m, "calib"):
        m.calib = s.calib


def flush(timeout: float = 10.0) -> None:
    """Wait until every press so far is in the file (tests; a session that closes)."""
    end = time.monotonic() + timeout
    while _jobs.unfinished_tasks and time.monotonic() < end:
        time.sleep(0.01)
