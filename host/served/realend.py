"""The session's end, as a collaborator RealLive owns (`RealLive.end`; round 19 #220: was a mixin base, which read the subclass's fields by
name). A Stop's cancel of the calibration work, the thread guard, the fatal end, and the shutdown. Logged under the name the session always had
(host.served.reallive). Its fields are the owner's: every read or write goes through `self.o` (the RealLive)."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from host import jsonlog
from host.base.threadguard import guarded
from . import realmodes, realsessionrec, runfiles

_LOG = logging.getLogger("host.served.reallive")
REAP_S = (
    0.5  # s between the tries at the companions a shutdown left running (each try joins for at most its own STOP_S)
)


class SessionEnd:
    """The end of one RealLive session. `o` is that RealLive (its fields, its locks, its stops), typed Any: naming RealLive here, even under
    TYPE_CHECKING, is an import edge back to reallive, which imports this module (tests/test_import_cycles.py). `fatal_exit` returns the
    server's exit hook (reallive.FATAL_EXIT, read at the call: it is set after import)."""

    def __init__(self, owner: Any, fatal_exit: Callable[[], Callable[[], None] | None]) -> None:
        self.o = owner
        self._fatal_exit = fatal_exit
        self._die_lock = threading.Lock()  # leaf lock: guarantees at-most-once fatal emission and shutdown spawn (N4)

    def cancel_jobs(self) -> None:
        """A Stop's cancel of the calibration work under way (StopAdmission.run_stop: on its own thread, after the token is given back): the
        page is told which job was stopped and what the calibration file took (round 18 #213); a failure is logged, never raised."""
        from host.calrun import caljobs  # lazy: defers aiohttp/numba

        try:
            report = caljobs.cancel_report()
        except Exception as e:  # noqa: BLE001 (a job or camd that cannot be cancelled is said; the Stop is not undone by it)
            jsonlog.event(
                _LOG,
                logging.ERROR,
                "job_cancel_failed",
                f"the Stop could not cancel the calibration job: {type(e).__name__}: {e}",
            )
            return
        if report is not None:
            self.send_job_stopped(report)

    def send_job_stopped(self, report: dict) -> None:
        """The one sender of a stopped job's report (round 18 #213; issue #235): the calrun.job.stop verb's handler and a Stop's cancel both
        call it, on every host (SIM, emulator, REAL: one RealLive). The log and the page get the same words; the page's frame carries the
        schema's fields (host/schema/page.schema.json $defs.job_stopped)."""
        jsonlog.event(
            _LOG,
            logging.WARNING,
            "job_stopped",
            report["text"],
            job=report["job"],
            stage=report["stage"],
            written=report["written"],
        )
        self.o._out(
            {
                "type": "job_stopped",
                "message": report["text"],
                **{k: report[k] for k in ("job", "stage", "written", "rev_before", "rev_after")},
            }
        )

    def guarded(self, fn, name: str):
        """The session's thread target under the guard (host/base/threadguard.py): a death of any kind ends the session (a thread that ends
        silently is a safety function gone)."""
        return guarded(fn, lambda e: self.die(f"the {name} thread died: {type(e).__name__}: {e}"))

    def die(self, message: str) -> None:
        """The session is over: told fatally, the other threads stopped, the machine braked and let go now (the hub's stop() finds it done)."""
        with self._die_lock:
            if self.o.fatal:
                return
            self.o.fatal = True
        try:
            jsonlog.event(
                _LOG, logging.CRITICAL, "fatal", f"fatal: {message}"
            )  # (the server's log, launchd's: the pages' sockets close at the fatal, and so does the process)
            # `fatal` first: the hub closes every page's socket at a message with fatal: true (hwc.serve.app _broadcast), so what follows it is lost
            self.o._out(
                {"type": "fatal", "why": message}
            )  # (the server exits once the drives are told stop; launchd restarts it)
            self.o._out({"type": "error", "message": f"{message}. Restart the server", "fatal": True})
        except Exception as e:  # noqa: BLE001 on_death must never raise or skip shutdown when a socket/loop is already closed
            jsonlog.event(
                _LOG, logging.ERROR, "fatal_emit_failed", f"fatal: notifying pages failed: {type(e).__name__}: {e}"
            )
        finally:
            self.o._stop.set()
            self.o._wake.set()
            threading.Thread(
                target=self.shutdown, name="real-close", daemon=True
            ).start()  # (off this thread: it ends now, the hub sees a dead session)

    def shutdown(self) -> None:
        """The link closed once: the companions stopped, the tick loop stopped, a stop written to the drives while the port is still open (never a
        release), the port let go. A port already gone cannot take the write: the firmware's silence handling holds the drives."""
        from .relink import Relink  # lazy: defers numba

        with (
            self.o._closing
        ):  # (Unplug.stop joins under it; nothing in demote waits on it, and demote takes only `swap`)
            with self.o.swap:  # `_closed` and the halt of every try are set under the lock demote uses: a try made after this is never made
                first = not self.o._closed  # (a second end, after an orderly shutdown, closes nothing: it still reaches the fatal exit below, #231)
                self.o._closed = True
                tries = [c for c in self.o.companions if isinstance(c, Relink)] if first else []
                for c in tries:
                    c.request_stop()
            if first:
                self._close_once()
                self._end_jobs()
            realmodes.join_finishers(
                realmodes.close_finishers(self.o)
            )  # the trial finishes still running: their evidence first (bounded); none starts after
            runfiles.join_saves(
                self.o
            )  # the run exports a finish or a recording started (bounded): written before the port is let go
            self.o.retry_pending_release()  # the last try at a release that stayed pending (it does not raise)
        exit_now = self._fatal_exit()  # the server's FATAL_EXIT (host/server.py sets it on reallive)
        if self.o.fatal and exit_now is not None:
            exit_now()

    def stop_each(self, companions: list) -> list[tuple[Any, str]]:
        """Each companion's stop, in order, even when an earlier one raised: (companion, name) of those that did not stop (stop() returned
        False, or raised). Companions whose stop() returns nothing are stopped and counted as stopped."""
        pending: list[tuple[Any, str]] = []
        for c in companions:
            try:
                if c.stop() is False:
                    pending.append((c, type(c).__name__))
            except Exception as e:  # noqa: BLE001 (one companion's failure is said, and the others still stop)
                pending.append((c, f"{type(c).__name__} ({type(e).__name__}: {e})"))
        return pending

    def _close_once(self) -> None:
        """The companions' stop, the session's close, the port's release: once per session (shutdown's first end, under `_closing`)."""
        stuck = self.stop_each(
            list(self.o.companions)
        )  # (outside `swap`: a join never holds it; a try still waiting on it finds its halt set, and closes what it opened)
        self.o.port.pending_stop = [name for _, name in stuck]
        with self.o.swap:
            try:
                realsessionrec.finish(
                    self.o, "closed"
                )  # (best effort: the process may end before its worker has written)
                self.o.session.close(stop=True)
            except Exception as e:  # noqa: BLE001 (said, not raised: the port's release and the fatal exit below still follow)
                jsonlog.event(
                    _LOG,
                    logging.ERROR,
                    "shutdown_close_failed",
                    f"shutdown: closing the session failed: {type(e).__name__}: {e}",
                )
            finally:
                if stuck:  # a thread still runs: the claim stays with the session until it ends (the reaper), not released under it
                    jsonlog.event(
                        _LOG,
                        logging.WARNING,
                        "shutdown_still_running",
                        f"shutdown: still running after stop: {', '.join(self.o.port.pending_stop)}; the port claim is kept until they end",
                    )
                    threading.Thread(
                        target=self.guarded(lambda: self._reap(stuck), "reap"), name="real-reap", daemon=True
                    ).start()
                else:
                    try:
                        self.o._let_go_port()  # (the port is let go: its marker beside the calibration, and the note, core/owner.py; even if close raised)
                    finally:
                        self.close_twin()

    def _end_jobs(self) -> None:
        """The Moves' jobs still open end with their reason, and the journal's rows are on disk (bounded: host/served/jobs.py close) before the longer
        waits of the shutdown, which launchd may cut short."""
        why = self.o.jobs.close("the hub ended on a fatal error" if self.o.fatal else "the hub shut down")
        if why is not None:
            jsonlog.event(
                _LOG,
                logging.ERROR,
                "job_rows_unsaved",
                f"shutdown: the last rows of the job journal may be lost: {why}",
            )

    def close_twin(self) -> None:
        """The hub's twin (its wall's process) goes with the last of what used it: the session closed and the companions stopped."""
        if self.o.twin is not None:
            self.o.twin.close()

    def _reap(self, stuck: list) -> None:
        """The companions a shutdown left running (a job that outlived its STOP_S), tried again until each has stopped, in their order (the
        shared judge last: it closes once its users ended); then the port is let go. Until then the claim stays (#399)."""
        while stuck:
            time.sleep(REAP_S)
            stuck = self.stop_each([c for c, _ in stuck])
            self.o.port.pending_stop = [name for _, name in stuck]
        with self.o.swap:
            self.o._let_go_port()
        self.close_twin()
        jsonlog.event(
            _LOG,
            logging.INFO,
            "shutdown_reaped",
            "shutdown: the companions that ran on have stopped; the port claim is let go",
        )
