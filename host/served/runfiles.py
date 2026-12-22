"""The run-files child and the saves (#486, #621): a recording's files are made in a child process of their own, not on the hub's heap. `save_soon` takes the run's arrays
from the tap and hands them to an export thread; the child (`RunFiles`) writes the tape and the replay document (host/served/realrecord.py `make`), one export at a
time on this machine; a replay-list remake and a calibration collect run there too. Lazy: no child until a save."""

from __future__ import annotations

from host.base.rigdata import PLATFORM
import atexit
import logging
import os
import threading
import time
from collections.abc import Sequence
from concurrent.futures import Future
from pathlib import Path
from typing import TYPE_CHECKING

from core import paths
from host.base.worker import Worker
from host.cal.calhist import LockBusy, flock
from host.jsonlog import event
from host.served.realrecord import make

if TYPE_CHECKING:
    from host.served.realrecord import ServedRecording

_LOG = logging.getLogger(__name__)
AUTO_YIELDED = "yielded"  # only an automatic recording handing the tap to an explicit one

IDLE_S = 1.0  # s a child is kept after its last word: nobody waits on one (below the worker's MIN_IDLE_S, which is for a child whose build an operator
# waits for). A save retires its child itself, before the next export may start
SAVE_JOIN_S = 150.0  # s the shutdown waits for the run exports in flight: the lock's wait (EXPORT_WAIT_S) and a 90 s run's own export (~10 s) with room
EXPORT_WAIT_S = (
    120.0  # s a save waits for the other hub's export before going ahead beside it: a 90 s run's export takes ~10 s
)
_RUNFILES_LOCK = threading.Lock()
_RUNFILES: Worker | None = None


def runfiles_worker() -> Worker:
    """The process's one run-files worker (lazy: created on the first save, which starts no child until its call)."""
    global _RUNFILES
    with _RUNFILES_LOCK:
        if _RUNFILES is None:
            _RUNFILES = Worker("host.served.runfiles:RunFiles", idle=IDLE_S)
            atexit.register(close_runfiles)
        return _RUNFILES


def close_runfiles() -> None:
    """Ends the worker and its child (the process's exit; a test module's end). The next save makes another."""
    global _RUNFILES
    with _RUNFILES_LOCK:
        w, _RUNFILES = _RUNFILES, None
    if w is not None:
        w.close()


def collect_tape(tape: str, dest: str, holds: bool) -> Future:
    """host/calrun/calmarks.py collect in the run-files child: it reads a tape whole, so not on the hub (#872)."""
    return runfiles_worker().call("collect", tape, dest, holds)


class RunFiles:
    """The run-files child's state (host/base/worker.py): the methods a save, a replay-list remake and a calibration collect call."""

    uncancellable = frozenset(
        {"make", "reindex"}
    )  # a Stop's cancel mark (an id high-water mark) must not skip these when they queue behind a longer call: a run's files would be lost

    def make(
        self,
        call,
        run,
        trim: object,
        name: str,
        label: str,
        meta: dict[str, object],
        out: str,
        sent: Sequence[object] | None = None,
        tapes: str | None = None,
        events: list[dict] | None = None,
        events_dropped: int = 0,
    ) -> dict[str, object]:
        return make(run.unwire(), trim, name, label, meta, out, sent, tapes, events, events_dropped)

    def reindex(self, call, out: str) -> None:
        """The replay page's list of the runs folder made again (hwc parses every document of it)."""
        from host.served.tape_export import reindex  # lazy: its IK and FK load in the child

        reindex(Path(out))

    def collect(self, call, tape: str, dest: str, holds: bool) -> dict[str, str]:
        """A finished recording's tape made the analyser's file (host/calrun/calmarks.py collect)."""
        from host.calrun import calmarks  # lazy: its routine store loads in the child

        return calmarks.collect(tape, dest, holds)


def save_soon(live, rec: ServedRecording, ended: str) -> None:
    """How the run ended is told at once (`ended`); the file is made in the run-files child (`make`, seconds) and told to the pages when it is
    written (`recorded`), or why not (a recording that cannot be made is told, not the session's end). Here only the run's arrays are taken from the tap. The one rule for every kind of recording (a session's,
    a script's, a trial's; #554): one with no sample period (fewer than two ticks, or all at one host time) is said to the page and nothing is
    written, as the exporter cannot take a period from it. An automatic segment yielding to an explicit recording only logs its end."""
    if not rec.writable():
        if ended == AUTO_YIELDED:  # realsessionrec._take logged rec_end; the handover can precede tick two
            return
        live._out(
            {
                "type": "error",
                "record": rec.name,  # (the recording this ends: host/client waits for it, #890)
                "message": f"record {rec.name}: fewer than two ticks at distinct host times were recorded: nothing written",
            }
        )
        return

    live.recs.saving.add(rec.name)  # (a delete of it waits: realruns.delete)
    live._out({"type": "ended", "name": rec.name, "ended": ended})
    try:
        rec.settle_imu()  # (off the tick's lock: save_soon is called after it is released)
        run, sent, events = rec.kept()
        args = (
            run.wire(),  # (its frame lists packed: what the child is sent)
            rec.trim,
            rec.name,
            rec.label,
            {**rec.meta, "ended": ended, "rig": PLATFORM},
            str(paths.runs_dir()),
            sent,
            str(paths.tapes_dir()),
            events,
            rec.events_dropped,
        )
        saver = threading.Thread(target=_save, args=(live, rec.name, ended, args), name="run export", daemon=True)
        live.recs.savers[:] = [t for t in live.recs.savers if t.is_alive()] + [
            saver
        ]  # (the shutdown joins them: a recording is not a daemon's to lose)
        saver.start()
    except Exception as e:  # noqa: BLE001 told on the page with the record's name
        live.recs.saving.discard(rec.name)
        live._out({"type": "error", "record": rec.name, "message": f"record {rec.name}: {type(e).__name__}: {e}"})


def join_saves(live) -> None:
    """The run exports still running at the shutdown get SAVE_JOIN_S together (a save waits up to EXPORT_WAIT_S for the other hub's export, then
    writes: both are covered), so the recordings are on disk before the port is let go."""
    end = time.monotonic() + SAVE_JOIN_S
    for t in list(live.recs.savers):
        t.join(max(0.0, end - time.monotonic()))


def _make_in_turn(args: tuple) -> dict[str, object]:
    """The files of one run, one export at a time on this machine (#621): the SIM and REAL hubs share the state folder, and two writer children at
    once put their two trees at 1.88 GB together (heavy-use target 1.5 GB). A lock held past EXPORT_WAIT_S is gone past: no recording is lost to it."""

    def make_files() -> dict[str, object]:
        worker = runfiles_worker()
        try:
            return worker.call("make", *args).result()
        finally:
            worker.retire()  # inside the lock: a finished child holds ~160 MB until it exits, which the other hub's export must not stack on

    try:
        with flock(paths.state_dir() / "export.lock", EXPORT_WAIT_S, f"{os.getpid()} run export"):
            return make_files()
    except LockBusy as e:
        event(
            _LOG,
            logging.WARNING,
            "export_lock_busy",
            f"another export still holds the lock after {EXPORT_WAIT_S:g} s ({e}): writing beside it",
        )
        return make_files()


def _save(live, name: str, ended: str, args: tuple) -> None:
    """The "run export" thread of one save: the files made, then the pages told, or why not."""
    try:
        res = _make_in_turn(args)
        live.recs.saving.discard(name)
        live._out({"type": "recorded", **res, "ended": ended})
    except Exception as e:  # noqa: BLE001 told on the page with the record's name
        live.recs.saving.discard(name)
        live._out({"type": "error", "record": name, "message": f"record {name}: {type(e).__name__}: {e}"})
