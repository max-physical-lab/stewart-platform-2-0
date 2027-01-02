"""The served machine's Stops (host/served/reallive.py owns one, `RealLive.stops`): hwc.serve.control.stops with what a Stop is on this machine:
the record of who pressed it (hwc/motor/stopnote.py) and the trim freeze a Stop establishes (the daemon's, told to it by the Stop's run before
the run returns and read back from its telemetry by the runner, #1678). A caller that holds the engine's or the runner's lock takes the
admission lock inside it, never the reverse (R->S, CAL->S)."""

from __future__ import annotations

from typing import Any, Callable, Protocol

from hwc.serve.control import stops

from hwc.motor import stopnote
from host.session.host import FreezeCell


class Trim(Protocol):
    """The trim's side of a Stop: the daemon told to freeze its trim by the Stop's run."""

    def freeze_trim(self) -> None: ...


class TrimFreeze:
    """The trim's side of a Stop (stopadmission.Trim): the daemon is told to freeze its trim by the Stop's run (`freeze_trim`, through the
    session's runner). The freeze itself is the daemon's (rtcore TrimState): the runner mirrors its telemetry bit into the host's freeze cell
    (hwc/serve/machine/runner.py `mirror_host`, #1678)."""

    def __init__(self, live):
        self._live = live

    def freeze_trim(self) -> None:
        session = self._live.session  # None: no session up, so no runner to tell
        if session is None:
            raise RuntimeError("no session up: the daemon trim freeze was not sent")
        session.runner.orders.freeze_trim()


class StopAdmission(stops.StopAdmission):
    """Every Stop call's run ends with the daemon told to freeze its trim (#1678: a Stop establishes the freeze, and a Stop held in the host is one
    the daemon never saw): after the run, so the G474 stop is first and the send is under no lock, and even when the run raised (a stopScript with
    nothing running is refused by its run, but it was admitted). A freeze the daemon does not confirm never refuses the Stop: it is recorded
    (`trim_freeze_error`, and the runner's own record and log row) and the Stop goes on (rule 13). The jobs `cancel` ends are the calibrations: a
    camd that does not answer for seconds (the lens record's stop) delays nothing but that thread (round 18 #211)."""

    def __init__(
        self,
        trim: Trim,
        run: Callable[[dict], str | None],
        answer: Callable[[Any, dict, str], None],
        start: Callable[[Callable[[], None]], None],
        cancel: Callable[[], None] | None = None,
        complete: Callable[[Any, dict], None] | None = None,
    ):
        def authored(msg: dict) -> str | None:
            with stopnote.author(
                msg.get(stopnote.BY)
            ):  # (the record of what stopped the machine names who pressed it, #777)
                return run(msg)

        super().__init__(authored, answer, start, cancel=cancel, complete=complete, settle=self._freeze_trim)
        self.freeze = (
            FreezeCell()
        )  # the trim's freeze: one cell for the served machine, bound into each session it opens (bind)
        self.trim_freeze_error: str | None = None  # the last Stop whose trim freeze the daemon did not confirm
        self._trim = trim

    def bind(self, session) -> None:
        """A session this served machine opens (its start, a demote, an adopt) shares the machine's freeze cell: the freeze outlives the session
        (round 12 #145). No session (RealLive starts with none while none is up), or one without a host (host None), has none to bind."""
        host = None if session is None else session.host
        runner = None if session is None else session.runner
        if runner is not None:
            runner.stop_pending = self.pending  # read without taking the admission lock while the runner lock is held
        if host is not None:
            self.freeze.value = (
                self.freeze.value or host.trim_frozen
            )  # a freeze either side holds survives the swap (fail closed); the runner's mirror re-reads the daemon's bit at its next tick either way
            host.freeze = self.freeze

    def _freeze_trim(self) -> None:
        try:
            self._trim.freeze_trim()
        except Exception as e:  # noqa: BLE001 — the Stop already went out; its freeze failure is recorded, never a refusal of it
            self.trim_freeze_error = f"{type(e).__name__}: {e}"
        else:
            self.trim_freeze_error = None
