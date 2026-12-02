"""The session's end, as RealLive's mixin (round 18 split of host/served/reallive.py by responsibility, no behaviour change): a Stop's cancel of the
calibration work, the thread guard, the fatal end, and the shutdown. Logged under the name the session always had (host.served.reallive)."""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING, Any, Callable

from host import jsonlog
from host.base.threadguard import guarded
from . import realmodes, realsessionrec

if TYPE_CHECKING:
    from .realsession import Session

_LOG = logging.getLogger("host.served.reallive")


class SessionEnd:
    """The methods RealLive has for its end; `self` is the RealLive (its fields, its locks and its stops)."""

    if TYPE_CHECKING:  # what RealLive (reallive.py) sets and defines, read by these methods: declared here, nothing at run time
        session: Session
        swap: Any  # (the session's swap lock)
        _closing: Any  # (the closing lock, taken before swap)
        _closed: bool
        fatal: bool
        companions: list[Any]
        pending_stop: list[str]
        _stop: threading.Event
        _wake: threading.Event
        _out: Callable[[dict], Any]

        def _stop_companions(self) -> list[str]: ...

        def _let_go_port(self) -> None: ...

        def retry_pending_release(self) -> None: ...

    def _cancel_jobs(self) -> None:
        """A Stop's cancel of the calibration work under way (StopAdmission.run_stop: on its own thread, after the token is given back): the
        page is told which job was stopped and what the calibration file took (round 18 #213); a failure is logged, never raised."""
        from host.calrun import caljobs  # lazy: defers aiohttp/numba

        try:
            report = caljobs.cancel_report()
        except Exception as e:  # noqa: BLE001 (a job or camd that cannot be cancelled is said; the Stop is not undone by it)
            jsonlog.event(_LOG, logging.ERROR, "job_cancel_failed", f"the Stop could not cancel the calibration job: {type(e).__name__}: {e}")
            return
        if report is not None:
            jsonlog.event(_LOG, logging.WARNING, "job_stopped", report["text"], job=report["job"], stage=report["stage"], written=report["written"])
            # the page's line: its fields (contract: host/schema/page.schema.json $defs.job_stopped); message is the same words as the log's
            self._out({"type": "job_stopped", "message": report["text"], **{k: report[k] for k in ("job", "stage", "written", "rev_before", "rev_after")}})

    def _guarded(self, fn, name: str):
        """The session's thread target under the guard (host/base/threadguard.py): a death of any kind ends the session (a thread that ends
        silently is a safety function gone)."""
        return guarded(fn, lambda e: self._die(f"the {name} thread died: {type(e).__name__}: {e}"))

    def _die(self, message: str) -> None:
        """The session is over: told fatally, the other threads stopped, the machine braked and let go now (the hub's stop() finds it done)."""
        if self.fatal:
            return
        self.fatal = True
        jsonlog.event(_LOG, logging.CRITICAL, "fatal", f"fatal: {message}")  # (the server's log, launchd's: the pages' sockets close at the fatal, and so does the process)
        # `fatal` first: the hub closes every page's socket at a message with fatal: true (hwc.serve.app _broadcast), so what follows it is lost
        self._out({"type": "fatal", "why": message})  # (the server exits once the drives are told stop; launchd restarts it)
        self._out({"type": "error", "message": f"{message}. Restart the server", "fatal": True})
        self._stop.set()
        self._wake.set()
        threading.Thread(target=self._shutdown, name="real-close", daemon=True).start()  # (off this thread: it ends now, the hub sees a dead session)

    def _shutdown(self) -> None:
        """The link closed once: the companions stopped, the tick loop stopped, a stop written to the drives while the port is still open (never a
        release), the port let go. A port already gone cannot take the write: the firmware's silence handling holds the drives."""
        from .relink import Relink  # lazy: defers numba

        with self._closing:  # (Unplug.stop joins under it; nothing in demote waits on it, and demote takes only `swap`)
            with self.swap:  # `_closed` and the halt of every try are set under the lock demote uses: a try made after this is never made
                if self._closed:
                    return
                self._closed = True
                tries = [c for c in self.companions if isinstance(c, Relink)]
                for c in tries:
                    c.request_stop()
            self.pending_stop = self._stop_companions()  # (outside `swap`: a join never holds it; a try still waiting on it finds its halt set, and closes what it opened)
            with self.swap:
                try:
                    realsessionrec.finish(self, "closed")  # (best effort: the process may end before its worker has written)
                    self.session.close(stop=True)
                except Exception as e:  # noqa: BLE001 (said, not raised: the port's release and the fatal exit below still follow)
                    jsonlog.event(_LOG, logging.ERROR, "shutdown_close_failed", f"shutdown: closing the session failed: {type(e).__name__}: {e}")
                finally:
                    if self.pending_stop:  # a thread still runs: the claim stays with the session, not released under it
                        jsonlog.event(_LOG, logging.WARNING, "shutdown_still_running", f"shutdown: still running after stop: {', '.join(self.pending_stop)}; the port claim is kept")
                    else:
                        self._let_go_port()  # (the port is let go: its marker beside the calibration, and the note, core/owner.py; even if close raised)
            realmodes.join_finishers(realmodes.close_finishers(self))  # the trial finishes still running: their evidence first (bounded); none starts after
            self.retry_pending_release()  # the last try at a release that stayed pending (it does not raise)
        from . import reallive  # lazy: FATAL_EXIT is the server's, set on that module (host/server.py)

        if self.fatal and reallive.FATAL_EXIT is not None:
            reallive.FATAL_EXIT()
