"""The Stop admission of the served machine (host/served/reallive.py mixes it in): the admitted epoch, the check a start makes under the lock,
the admission guard for a Follow turned on, and the Stop's freeze of the trim and Follow (closed FIRST, then the epoch is bumped)."""

from __future__ import annotations

from typing import Any


class StopGate:
    """The Stop bookkeeping `RealLive` keeps: `_stop_epoch`, `_stops` (the admission lock), `vision`, `session`."""

    _stop_epoch: int
    _stops: Any
    _cmd: Any
    vision: Any
    session: Any

    def _stop_everything_trim(self) -> None:
        """A Stop closes Vision Follow and freezes the host's trim where it is (host.py _retrim): a Stop holds everything. The freeze is
        cleared only by a new drive's install (RealLive.drive, RealLive.start_trial, as their last step); hold() sets it again."""
        vision, session = getattr(self, "vision", None), getattr(self, "session", None)  # (a test stub may have neither)
        if vision is not None:
            vision.set_follow(False)
        if session is not None:
            session.host.trim_frozen = True

    def admission_guard(self, epoch: int | None, fn):
        """`fn` under the admission lock with the Stop check: a Stop's admission (command: its epoch bump and the Follow close) takes that lock too,
        so a Follow turned on here is either before the Stop's close (which then closes it) or refused (the Stop came first)."""
        with self._stops:
            self.check_stop(epoch)
            return fn()

    def admitted_epoch(self) -> int:
        """The Stop count a command was admitted under (`command`): what a start checks its certification against (`drive`), so a Stop that
        came after the command was admitted voids it, even one that landed before the start took its snapshot. On a thread that runs no command
        (a direct call): the current count."""
        epoch = getattr(self._cmd, "epoch", None)
        return self._stop_epoch if epoch is None else epoch

    def check_stop(self, epoch: int | None) -> None:
        """A mode certified since the Stop count was `epoch` (taken before the certification): ValueError if a Stop came since, even one
        followed by an Enable (DV6). None: nothing to check. Callers hold the tick's lock, where the mode is installed."""
        if epoch is not None and epoch != self._stop_epoch:
            raise ValueError("not run: a Stop came while it was certified")
