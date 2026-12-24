"""The motion space's slow questions, answered on a thread of the process (host/safety/planner.py): a way out of a rest outside the space walked
on the meshes (4–16 s on felix, longer on a loaded laptop), a script's check, the way home planned, a recorded run's file. The host's
tick must not wait on them: the walks' kernels hold no GIL (space/nbjit.py; under coal, which did, the plant ran at 0.68 of its idle speed
while a way out was walked on a thread, so they took a process with a collider of its own). One planner per motion space (`Walks`: its
own Safety, a lane of the one collider), shared by every session of the process, at the default QoS class: someone always waits on a way
out while the machine only holds still (at utility, an overloaded felix crawled for minutes). A command waiting on a call (a Go, a script's
start: host/served/realmove.py, realscripts.py) is said in the frames as `certifying` (`Watch`); one stuck past GRACE after it was cancelled
is abandoned and the calls behind it go to a new thread (host/safety/planner.py restart).
"""

from __future__ import annotations

import atexit
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Protocol

from host.base.refused import START_UNDER_WAY, Refused
from host.base.worker import CallFuture
from host.safety.planner import Planner

GRACE = 5.0  # s a cancelled walk gets to stop at its next sample before it is abandoned


def restart_after_grace(walks: Planner, f: CallFuture) -> None:
    """`f` was cancelled: if it still runs after GRACE (a walk that does not stop at its next sample), its child is restarted, which
    fails `f` ("the worker stopped") and hands the calls queued behind it to a new one. Bounds a Stop's wait on a walk that keeps talking
    (the wait itself runs out only on the worker's silence, worker.CallFuture.answer: #416 review)."""

    def restart() -> None:
        if not f.done() and walks.running == f.id:
            walks.restart()

    t = threading.Timer(GRACE, restart)
    t.daemon = True
    t.start()


class Call(Protocol):
    """The call the planner runs (host/safety/planner.py _Call): its cancel flag and its progress hearer."""

    def cancelled(self) -> bool: ...

    def progress(self, stage: str, fraction: float | None) -> None: ...


def at(stage: str, fraction: float) -> tuple[str, int]:
    """A walk's progress as the frames say it: (stage, percent)."""
    return stage, round(100 * min(max(fraction, 0.0), 1.0))


@dataclass
class Watch:
    """A certification a command waits for, said in the frames (`certifying`, host/served/realframe.py). `about` is what is certified:
    {kind: move|script|record|balance|stream, name, …} plus the keys the page reads (a move's `move` and `mode`, a balance's `mode`). A certification
    is one or more worker calls (a script: its check, then its way home), one at a time; `begin(share)` starts a call and `attach` hands its
    future over; `stage` is the worker's own name for what the call does, or why it has not started.

    The percent is the whole certification's (one per Watch, so per start), never a call's: a call's words fill its `share` (lo, hi) of it,
    a word is at most 99 (`finish` is the call's end: its share's end, 100 for the last), and the percent never goes back across calls.
    A stage the worker does not measure says its name and no percent. `cancel` is a Stop: the call is cancelled at its next sample (the
    worker's own cancel), and `stopped` tells the command (host/served/realscripts.py `_ask`) that nothing it was certifying is to be
    installed. `worker` is None until the worker is made: a Stop before that is seen at the attach."""

    about: dict[str, object]
    worker: Planner | None = None
    future: CallFuture | None = None
    at: dict[str, object] = field(default_factory=dict)  # the current call's stage and percent (what the frames say)
    stopped: bool = False
    why: str = "a Stop came while it was certified"  # what `stopped` says (`cancel(why)`: a command that came after it ended the need, #1122)
    code: str | None = None  # the refusal's, beside `why` (host/base/refused.py)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _gen: int = 0  # the current worker call (`begin`)
    _share: tuple[float, float] = (0.0, 1.0)  # the current call's place in the whole certification
    _peak: int | None = None  # the whole certification's largest percent (never goes back)

    def begin(self, share: tuple[float, float] = (0.0, 1.0)) -> int:
        """A new worker call starts, its words in `share` of the whole percent. -> its generation: its progress is told with it (`progress`), so
        a word from the call before, still on its way, is not this call's."""
        with self._lock:
            self._gen += 1
            self.future, self.at, self._share = None, {}, share
            return self._gen

    def attach(self, f: CallFuture) -> None:
        """The worker call now being certified (`begin` came first); a Stop that came before it cancels it at once."""
        with self._lock:
            self.future = f
            if self.stopped and self.worker is not None:
                self.worker.cancel(f)
                restart_after_grace(self.worker, f)

    def progress(self, stage: str, fraction: float | None, gen: int | None = None) -> None:
        """A stage's word: `fraction` None is a stage that is not measured (its name only, no percent). The percent is the whole's: the
        call's fraction mapped into its share, at most 99 (`finish` gives the end)."""
        with self._lock:
            if gen is not None and gen != self._gen:
                return
            if fraction is None:
                self.at = {
                    "stage": stage,
                    **({"percent": self._peak} if self._peak is not None else {}),
                }  # (the percent so far stays)
                return
            lo, hi = self._share
            name, pct = at(stage, lo + (hi - lo) * min(max(fraction, 0.0), 1.0))
            pct = min(pct, 99)
            self._peak = pct if self._peak is None else max(pct, self._peak)
            self.at = {"stage": name, "percent": self._peak}

    def finish(self, gen: int | None) -> None:
        """The call answered: the whole percent reaches the end of its share (100 for the last call)."""
        with self._lock:
            if gen is None or gen != self._gen:
                return
            top = round(100 * self._share[1])
            self._peak = top if self._peak is None else max(top, self._peak)
            self.at = {**self.at, "percent": self._peak}

    def cancel(self, why: str | None = None, code: str | None = None) -> None:
        """A Stop (or `why`, with its refusal's `code`: a later command that supersedes it, a bench hold that ended): the certification's call is cancelled (checked by the walk between samples); what
        it returns is not installed."""
        with self._lock:
            if why is not None:
                self.why, self.code = why, code
            self.stopped = True  # (last: `check` reads the three with no lock)
            if self.worker is not None and self.future is not None and not self.future.done():
                self.worker.cancel(self.future)
                restart_after_grace(self.worker, self.future)

    def check(self, what: str = "") -> None:
        """Refused once it was cancelled: nothing is installed of what it was for. `what`: the prefix of the words."""
        if self.stopped:
            raise Refused(f"{what}not run: {self.why}", code=self.code)

    def state(self) -> dict[str, object]:
        """What is certified, and its stage: the walk's own, or until it reports one, why it has not started."""
        with self._lock:
            future, at = self.future, dict(self.at)
        waits = self.worker.waiting(future) if self.worker is not None and future is not None and not at else None
        return {**self.about, **({"stage": waits} if waits else at)}


class Starting(Protocol):
    """The hub a start runs on (host/served/reallive.py RealLive): `planning`, the start under way."""

    planning: Watch | None


_PLANNING = threading.Lock()  # a start's look at `planning` and its own place there are one step


@contextmanager
def certifying(live: Starting, watch: Watch, gives_way: bool = False) -> Iterator[None]:
    """`watch` is the session's `planning` within: what the frames say as `certifying`, and what a Stop, a `mode idle` or a Release cancels. A start is
    in it from before its first wait (for the setpoint to stand: host/served/realsession.py wait_still) until its drive has returned: a Stop in
    the gap before the install cancels it too (host/served/realscripts.py stop). `gives_way`: Refused while another start is under way (the idle park's,
    on a thread of its own: in the other's place it would take the cancels meant for that one). Any other start ends the one it finds under way, the
    park's: with its place gone, no later cancel would reach it."""
    with _PLANNING:
        if (other := live.planning) is not None:
            if gives_way:
                raise Refused("not run: another start is under way", code=START_UNDER_WAY)
            other.cancel("another start took its place")
        live.planning = watch
    try:
        yield
    finally:
        if live.planning is watch:  # (the idle park's Go starts on a thread of its own: not another start's)
            live.planning = None


PLANNERS: dict[str, Planner] = {}  # per motion space: the process's sessions share it (a rebuild keeps it)
_lock = threading.Lock()  # the warm-up thread and a command may ask at once: one check-and-make, one planner per space


def planner(signature: str) -> Planner:
    with _lock:
        if signature not in PLANNERS:
            for old in PLANNERS.values():  # npm run space since: the old space's is moot
                old.close()
            PLANNERS.clear()
            PLANNERS[signature] = Planner("host.served.certjobs:Walks", signature)
        return PLANNERS[signature]


def _close() -> None:
    with _lock:
        for w in PLANNERS.values():
            w.close()
        PLANNERS.clear()


atexit.register(_close)
