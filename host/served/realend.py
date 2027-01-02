"""The session's end on this machine (`RealLive.end`), over hwc.serve.machine.end: what a Stop's cancel says of the calibration work, and what
the shutdown closes. Logged under the session's name (host.served.reallive)."""

from __future__ import annotations

import logging

from hwc.ops import jsonlog
from hwc.serve.machine import end

from . import realhold, realmodes, runfiles

_LOG = logging.getLogger("host.served.reallive")


class SessionEnd(end.SessionEnd):
    """`o` is the RealLive, typed Any by the base: naming RealLive here, even under TYPE_CHECKING, is an import edge back to reallive, which
    imports this module. `fatal_exit` returns the server's exit hook (reallive.FATAL_EXIT, read at the call: it is set after import)."""

    name = "real"
    logger = _LOG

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

    def shutdown(self) -> None:
        from .relink import (
            Relink,
        )  # lazy: defers numba; before the shutdown's locks, so no import runs while they are held

        self._relink: type = Relink
        super().shutdown()

    def halt(self) -> None:
        for c in self.o.companions:
            if isinstance(c, self._relink):
                c.request_stop()

    def still_running(self, names: list[str]) -> None:
        self.o.port.pending_stop = names

    def before_close(self) -> None:
        realhold.close(self.o)  # (the process may end before its worker has written: `shutdown` waits, bounded)

    def close_machine(self) -> None:
        self.o.session.close(stop=True)

    def release(self) -> None:
        self.o._let_go_port()  # (the port is let go: its marker beside the calibration, and the note, core/owner.py)

    def dispose(self) -> None:
        self.close_twin()

    def close_twin(self) -> None:
        """The hub's twin (its wall's process) goes with the last of what used it: the session closed and the companions stopped."""
        if self.o.twin is not None:
            self.o.twin.close()

    def after_close(self) -> None:
        """The Moves' jobs still open end with their reason, and the journal's rows are on disk (bounded: host/served/jobs.py close) before the
        longer waits of the shutdown, which launchd may cut short."""
        why = self.o.jobs.close("the hub ended on a fatal error" if self.o.fatal else "the hub shut down")
        if why is not None:
            jsonlog.event(
                _LOG,
                logging.ERROR,
                "job_rows_unsaved",
                f"shutdown: the last rows of the job journal may be lost: {why}",
            )

    def finish(self) -> None:
        # the trials' verdicts, then the run exports: written before the port is let go
        self.o.trials.finishes.close(realmodes.FINISH_JOIN_S)
        self.o.recs.saves.close(runfiles.SAVE_JOIN_S)
        self.o.retry_pending_release()  # the last try at a release that stayed pending (it does not raise)
