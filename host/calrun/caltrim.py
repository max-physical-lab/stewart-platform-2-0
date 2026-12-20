"""Vision Follow on the platform rig: an incremental correction of one leg's zero with verified calibration. The board may be off, on or moving.
Camera recovery owns calibration while the zeros are unconfirmed or only the whole turns are known.

The increment goes into the host's calibrated zero error at once (`host.cal`, crank rad, under the tick's lock); the host ramps its trim
there on its own ticks at host/rules/level.py RAMP (host/session/host.py retrim: in every mode it is taken, except after a Stop: a Stop
freezes the trim where it is until a drive starts, and a trim a Stop has voided is refused here), so the leg moves by it smoothly under
whatever the mode sends. A Stop holds everything, so no increment moves a held machine. Increments compose: each is added to what is there, so presses, a vision loop's corrections
and a press during one of them all add up (a lost step is only one increment less: the next one goes on from where the leg is).

The file follows on a thread of its own: each write takes the running zero as it is when it runs (`host.cal`, the session's: every zero
writer on this hub — re-zero, zero apply, restore, trims — keeps it current), retried while the store is busy. Not an increment on the
file's own zero: a restart runs the file's `zero` and only reports `trim_pending`, so an increment on a pending one stacked on what no
session ran (11-30, real machine: leg 1's −18° knock written twice, −44.5°). Beyond MAX_ZERO the file keeps its last zero in range and
`trim_pending` holds the running six. Without a file (the emulator) the trim is the host's only.
"""

from __future__ import annotations

import queue
import threading
import time
from contextlib import contextmanager

import numpy as np

from host.cal import calhist
from host.cal import calib as _calib
from host.cal.calstore import LOCK_WAIT_S, CalStore, Conflict, origin_of
from host.rules import zeros

RETRY_S, RETRIES = 0.2, 50  # the store busy (its lock taken): try again, for up to ~10 s
_jobs: queue.Queue = queue.Queue()
_worker: threading.Thread | None = None
_start = threading.Lock()


def trim(live, leg: int, deg: float, origin: dict | None = None, epoch: int | None = None, *, source=None) -> str:
    """Leg `leg` moves by `deg` crank degrees: its zero by −deg (the host sends q − zero), now in memory, then in the file. `origin`
    (origin_of) is who asked for it: the page's trim, or the vision follow's loop. `epoch` (the Stop count the caller was admitted under) is
    checked by the one admission helper, under the runner's lock: a Stop since refuses the increment, a trim a Stop froze too."""
    if not (0 <= leg < 6 and np.isfinite(deg) and deg != 0):
        raise ValueError("trim: a leg (0-5) and a step in degrees (not 0)")
    s = live.session if source is None else source
    dz = -np.radians(deg)

    def write() -> None:
        if live.session is not s:
            raise ValueError("vision follow: the source session is no longer active")
        if zeros.trust_of(s.machine) is not zeros.ZeroTrust.HOME_VERIFIED:
            raise ValueError("vision follow: finish camera calibration at Home before trimming a leg")
        cal = np.zeros(6) if s.host.cal is None else np.asarray(s.host.cal, float).copy()
        cal[leg] += dz
        # the running zero moves: the turns-proven state ends first (host/rules/zeros.py)
        zeros.end_turns_proven(s.machine)
        s.host.cal = cal

    live.stops.commit(
        epoch, s.runner.lock, write, trim=True
    )  # the Stop check and the in-memory write, under the runner's lock (no rollback)
    if s.calib.rev is None:
        return f"leg {leg} {deg:+g}° (this session only: no calibration file behind it)"
    post_job((s, f"trim leg {leg} {deg:+g}", origin or origin_of("trim", verb="calrun.trim"), live))
    return f"leg {leg} {deg:+g}°"


def post_job(job) -> None:
    global _worker
    with _start:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_drain, name="caltrim", daemon=True)
            _worker.start()
    _jobs.put(job)


def _drain() -> None:
    while True:
        s, reason, origin, live = _jobs.get()
        try:
            save_snapshot(s, reason, origin, live)
        except Exception as e:  # noqa: BLE001 a write that failed for good is said in the log; the host's trim stays (it is the machine's)
            if (
                s.log is not None
            ):  # (a session without a log is a test's stub: the failure still ends this job, never the thread)
                s.log.add("trim_not_saved", reason=reason, error=repr(e))
        finally:
            _jobs.task_done()


def save_snapshot(s, reason: str, origin: dict, live=None) -> None:
    """The running zero (host.cal) as the file's; beyond MAX_ZERO into trim_pending. Optimistic publish (round 19 #217): the snapshot copy
    under the runner's lock is O(1); the store write (which may wait for the file lock, ~10 s) runs OUTSIDE the lock, so the tick never waits
    on it. The publish is then checked under the lock: if an operator's zero changed host.cal meanwhile (its write and its change are one
    section under the lock), the snapshot is stale and is written again with the newer zero. Bounded: RETRIES attempts, then the error says so.
    A Stop mid-stage needs no discard: a Stop changes no zero (it holds the machine; the trim freeze is in trim's admission), so the value the
    publish compares is still the running zero and the write it makes is the one the file should hold."""
    file_rev = None  # the rev of this save's own last write (None: the memory's rev, until a write of this save lands)
    for _ in range(RETRIES):
        with s.runner.lock:  # (the snapshot: the running zero and the rev it belongs to, together)
            cal = None if s.host.cal is None else [float(z) for z in s.host.cal]
            mem_rev = s.calib.rev
        if cal is None:  # (the host dropped its calibration: no closed pose; nothing of it to keep)
            raise ValueError("no running zero: the host dropped its calibration")
        path, geom = _calib.default_path(), s.geom
        put = _calib.trim_put(cal, calhist.now())
        try:
            doc = update_with_retry(
                path, geom, put, reason, origin, mem_rev if file_rev is None else file_rev, live, s
            )  # (conditional on the rev the file holds before this write: #210)
        except Conflict as e:
            if e.kind != "rev":
                raise
            file_rev = None  # the file moved (an operator's zero): wait for its publish, then snapshot again at the memory's rev
            time.sleep(RETRY_S)
            continue
        file_rev = doc["rev"]
        with s.runner.lock:  # compare-and-publish: the zero and the rev the memory holds are still the running ones
            if s.host.cal is not None and [float(z) for z in s.host.cal] == cal and s.calib.rev == mem_rev:
                s.calib = _calib.adopt(s.calib, doc, cal)
                return
    raise Conflict("the running zero kept changing during the save: not published", kind="busy")


@contextmanager
def _publication(live, source):
    with live.cal_publication:
        if live.session is not source:
            raise ValueError("vision follow: the source session is no longer active")
        yield


def update_with_retry(path, geom, put, reason: str, origin: dict, rev: int | None, live=None, source=None) -> dict:
    """The store write, retried while its file lock is busy. Conditional on `rev` (the rev the snapshot was taken at), guarded on the zero: a
    zero written to the file since (a camera re-zero publish is still pending) raises Conflict(`rev`) to the caller, which snapshots again (#210:
    a stale snapshot never overwrites a newer zero). Other keys (a current, say) do not conflict: the trim writes only the zero.
    Called WITHOUT the runner's lock."""
    for k in range(RETRIES):
        try:
            return CalStore(path, geom, lock_timeout=LOCK_WAIT_S).update(
                "host:trim",
                reason,
                put,
                expect_rev=rev,
                guard=("zero",),
                origin=origin,
                publication=None if live is None else lambda: _publication(live, source),
            )
        except Conflict as e:
            if e.kind != "locked" or k == RETRIES - 1:
                raise
            time.sleep(RETRY_S)
    raise AssertionError("unreachable")


def flush(timeout: float = 10.0) -> None:
    """Wait until every press so far is in the file (tests; a session that closes)."""
    end = time.monotonic() + timeout
    while _jobs.unfinished_tasks and time.monotonic() < end:
        time.sleep(0.01)
