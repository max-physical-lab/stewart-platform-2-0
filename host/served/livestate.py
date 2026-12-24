"""Lifecycle-grouped state holders owned by RealLive (host/served/reallive.py).

Keeps port-claim release/retry, trial/finisher lifecycle, and recording-tap state grouped by lifetime and lock domain so
RealLive stays focused on session coordination rather than accumulating flat attributes."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from host import jsonlog
from ..cal.calstore import CalStore, Conflict

_LOG = logging.getLogger("host.served.reallive")
RELEASE_WAIT = (
    0.5  # s: a port release waits this long for the calibration store's lock; past it the release stays pending
)


class PortClaimState:
    """Owns the current serial-port claim (`serial_token`), refused releases awaiting retry (`pending_release`), and the
    companion names still stopping at shutdown (`pending_stop`).

    `_pending_lock` guards `pending_release`; `retry_lock` serializes retries (a relink thread vs shutdown). Refusals
    (`Conflict` / `OSError`) never escape `release_claim`, `let_go`, or `retry_pending`."""

    def __init__(self, release_wait: float = RELEASE_WAIT) -> None:
        self.serial_token: str | None = None
        self.pending_release: list[str] = []
        self.pending_stop: list[str] = []
        self._pending_lock = threading.Lock()
        self.retry_lock = threading.Lock()
        self.release_wait = release_wait

    def let_go(self, release: Callable[[str], None] | None = None) -> None:
        """Release the current session's port claim (its marker and note). Never raises on store refusal."""
        token, self.serial_token = self.serial_token, None
        if token is not None:
            (self.release_claim if release is None else release)(token)

    def release_claim(self, token: str) -> None:
        """Lets one port claim go. A store refusal (`Conflict`) or `OSError` keeps the claim in `pending_release`."""
        try:
            CalStore(lock_timeout=self.release_wait).release_serial(token)
        except (Conflict, OSError) as e:
            self.keep_pending(token, e)

    def keep_pending(self, token: str, e: Exception) -> None:
        """Keeps a refused release for the next retry and logs the current pending count."""
        with self._pending_lock:
            self.pending_release.append(token)
            n = len(self.pending_release)
        jsonlog.event(
            _LOG,
            logging.WARNING,
            "release_pending",
            f"serial: the port's release is pending ({type(e).__name__}: {e}); {n} pending; the next try or the shutdown retries them",
            pending=n,
        )

    def retry_pending(self, release: Callable[[str], None] | None = None) -> None:
        """Retries pending releases once each, one retry pass at a time. A token leaves the list before its attempt so none
        is released twice; a refused attempt puts it back."""
        fn = self.release_claim if release is None else release
        with self.retry_lock:
            with self._pending_lock:
                tokens = list(self.pending_release)
                self.pending_release.clear()
            for i, token in enumerate(tokens):
                try:
                    fn(token)
                except BaseException:
                    rest = tokens[i + 1 :]
                    if rest:
                        with self._pending_lock:
                            self.pending_release[:0] = rest
                    raise


@dataclass
class TrialState:
    """Active balance/real trial state (under runner.lock) and its shutdown-bounded trial-finish threads (`finish_lock`)."""

    trial: Any = None
    meter: Any = None
    sig: str = "none"
    mark: Any = None
    camera: Any = None  # the trial's hold on the camera's frames (host/served/realsensor.py Hold), released where the trial ends (realhold.locked)
    finishers: list[threading.Thread] = field(default_factory=list)
    finish_lock: threading.Lock = field(default_factory=threading.Lock)
    finish_closed: bool = False


@dataclass
class RecordingState:
    """Active script recording, session recording (`rec start`/`end`), and runs being written by the certify worker."""

    recording: Any = None
    saving: set[str] = field(default_factory=set)
    savers: list[Any] = field(
        default_factory=list
    )  # the run-export threads (host/served/runfiles.py save_soon): the shutdown waits for them
    session_rec: Any = None
    auto: Any = None  # the automatic recording's on or off (host/served/autorecord.py Switch)
    auto_retry_t: float = 0.0  # time.monotonic() before which the automatic recording is not tried again (host/served/realsessionrec.py watch)

    def names(self) -> set[str]:
        """The names of the recordings being taken or written: taken, though no file says so yet."""
        return self.saving | {r.name for r in (self.session_rec, self.recording) if r is not None}
