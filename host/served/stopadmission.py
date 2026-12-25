"""The served machine's Stop admission (host/served/reallive.py owns one, `RealLive.stops`): the Stop count, the pending Stop tokens and the
epochs of the admitted commands, under one lock (`lock`, the admission lock), a Stop's effect at admission (Follow's close, through the
`trim` collaborator the session gives), and the trim freeze a Stop establishes (the daemon's, told to it by the Stop's run before the run
returns and read back from its telemetry by the runner, #1678). It reads no other state and takes no other lock except one: the Stop's Follow
close (TrimFreeze.close_follow -> vision.set_follow -> the Follow's lock V) runs under `lock`, so the order is S -> V (never V -> S).
A caller that holds the engine's or the runner's lock takes `lock` inside it, never the reverse (round 11 doc fix; order R->S, CAL->S, S->V)."""

from __future__ import annotations

import threading
from typing import Any, Callable, Protocol

from host.link import stopnote
from host.served.realstops import StopQueue
from host.session.host import FreezeCell

PENDING_WHY = "a Stop is still being applied: the machine is stopping; send it again once it has stopped"


class Trim(Protocol):
    """The trim's side of a Stop: Follow closed at admission, the daemon told to freeze its trim by the Stop's run (its telemetry bit,
    mirrored into the host, is then read here by Follow's on and the trim writes' check)."""

    def close_follow(self) -> None: ...

    def freeze_trim(self) -> None: ...

    def frozen(self) -> bool: ...


class TrimFreeze:
    """The trim's side of a Stop (stopadmission.Trim): Follow is closed at a Stop's admission (under the admission lock), and the daemon is
    told to freeze its trim by the Stop's run (`freeze_trim`, through the session's runner). The freeze itself is the daemon's (rtcore
    TrimState): the runner mirrors its telemetry bit into the host's freeze cell (host/served/rtrun.py `mirror_host`, #1678). The session's
    fields are read here, not in the admission."""

    def __init__(self, live):
        self._live = live

    def close_follow(self) -> None:
        vision = self._live.vision  # None: no vision calibration
        if vision is not None:
            vision.set_follow(False)

    def freeze_trim(self) -> None:
        session = self._live.session  # None: no session up, so no runner to tell (as frozen)
        if session is None:
            raise RuntimeError("no session up: the daemon trim freeze was not sent")
        session.runner.freeze_trim()

    def frozen(self) -> bool:
        session = self._live.session
        return session is not None and session.host.trim_frozen


class StopAdmission:
    """`epoch`: the Stops admitted so far. `tokens`: the Stops admitted and not yet applied (a token per Stop call, given back when its state is
    applied); a driving command is refused while any is pending. `admitted`: id(msg) -> the epoch a queued command was admitted under."""

    def __init__(
        self,
        trim: Trim,
        run: Callable[[dict], str | None],
        answer: Callable[[Any, dict, str], None],
        start: Callable[[Callable[[], None]], None],
        cancel: Callable[[], None] | None = None,
        complete: Callable[[Any, dict], None] | None = None,
    ):
        self.lock = threading.Lock()  # the admission lock; pending() reads the token count without taking it
        self._cancel = (
            cancel  # a Stop's cancel of the calibration jobs under way (after its run; under no lock: see run_stop)
        )
        self.freeze = (
            FreezeCell()
        )  # the trim's freeze: one cell for the served machine, bound into each session it opens (bind)
        self.trim_freeze_error: str | None = (
            None  # the last Stop whose trim freeze the daemon did not confirm (run_stop)
        )
        self.epoch = 0
        self.tokens = 0
        self.admitted: dict[int, int] = {}
        self._trim = trim
        self.queue = StopQueue(
            run=self.run_stop, answer=answer, start=start, complete=complete
        )  # the Stops' calls: each run gives its token back
        self._run = run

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

    def submit_stop(self, kind: Any, page: Any, msg: dict) -> None:
        """A Stop's call on the queue. The caller holds the Stop's token; a Stop that joins a waiting call gives its own back at once."""
        if not self.queue.submit(kind, page, msg):
            self.give_token()

    def run_stop(self, msg: dict) -> str | None:
        """One Stop call's run: the machine is stopped by it (the G474 stop goes out before any lock). Then, still before the Stop's token is
        given back, the daemon is told to freeze its trim (#1678: a Stop establishes the freeze, and a Stop held in the host is one the
        daemon never saw): after the run, so the G474 stop is first and the send is under no lock, and even when the run raised (a stopScript
        with nothing running is refused by its run, but it was admitted, and every admitted Stop establishes the freeze). A freeze the daemon
        does not confirm never refuses the Stop: it is recorded (`trim_freeze_error`, and the runner's own record and log row) and the Stop
        goes on (rule 13). Then the token is given back, so a driving command is admitted at once, and the calibration jobs under way are
        cancelled on a thread of their own (`cancel`): a camd that does not answer for seconds (the lens record's stop) delays nothing but
        that thread (round 18 #211)."""
        try:
            with stopnote.author(
                msg.get(stopnote.BY)
            ):  # (the record of what stopped the machine names who pressed it, #777)
                return self._run(msg)
        finally:
            try:
                self._trim.freeze_trim()
            except Exception as e:  # noqa: BLE001 — the Stop already went out; its freeze failure is recorded, never a refusal of it
                self.trim_freeze_error = f"{type(e).__name__}: {e}"
            else:
                self.trim_freeze_error = None
            self.give_token()
            if self._cancel is not None:
                threading.Thread(target=self._cancel, name="stop-cancel", daemon=True).start()

    def pending(self) -> bool:
        """A Stop is admitted but its state is not applied yet: a driving command is refused (`admit`)."""
        return self.tokens > 0

    def take_token(self) -> None:
        """A pending token for a Stop's state that is handed on (a busy lock's thread, powerverb): given back by `give_token`."""
        with self.lock:
            self.tokens += 1

    def give_token(self) -> None:
        with self.lock:
            self.tokens -= 1

    def admit(self, key: Any, kind: Any, is_stop: bool, msg: dict, drives: frozenset) -> str | None:
        """A command's admission: a driving command is refused while a Stop is pending (its token is taken with the Stop's epoch bump, so a drive
        checked before the Stop cannot be admitted after it: round 9 BLOCK 2). A Stop closes Follow FIRST, then bumps the
        epoch and takes its token; the token and the bump happen even when the close raises (round 10 B6: a Stop never disappears). Returns the
        refusal's words, or None when admitted (`admitted` holds its epoch)."""
        with self.lock:
            if not is_stop and self.tokens > 0 and msg.get("type") in drives:
                return PENDING_WHY
            if is_stop:
                try:
                    self._trim.close_follow()
                finally:
                    self.epoch += 1
                    self.tokens += 1
            self.admitted[key] = self.epoch
        return None

    def take_admitted(self, key: int) -> int | None:
        """The epoch a queued command was admitted under (taken off the table by its run)."""
        with self.lock:
            return self.admitted.pop(key, None)

    def drop_admitted(self, key: int) -> None:
        with self.lock:
            self.admitted.pop(key, None)

    def admitted_epoch(self, command_epoch: int | None) -> int:
        """The Stop count a command was admitted under: what a start checks its certification against, so a Stop that came after the command
        was admitted voids it. None (a thread that runs no command): the current count."""
        return self.epoch if command_epoch is None else command_epoch

    def came_since(self, epoch: int | None) -> bool:
        """Whether a Stop was admitted since the Stop count `epoch` (a brief read under the admission lock; None: nothing to compare)."""
        with self.lock:
            return epoch is not None and epoch != self.epoch

    def check(self, epoch: int | None) -> None:
        """A mode certified since the Stop count was `epoch` (taken before the certification): ValueError if a Stop came since, even one
        followed by an Enable (DV6). None: nothing to check. Callers hold the tick's lock, where the mode is installed."""
        if epoch is not None and epoch != self.epoch:
            raise ValueError("not run: a Stop came while it was certified")

    def trim_check(self, epoch: int | None) -> None:
        """Reject a trim whose admission was voided or whose freeze is set."""
        self.check(epoch)
        if self._trim.frozen():
            raise ValueError(
                "vision follow: a Stop, or zeros that fit no pose, froze the trim: a new drive must start before a trim moves a leg"
            )

    def precheck(self, epoch: int | None, *, trim: bool = False) -> None:
        """The Stop check BEFORE a durable write (#264, #262): a write that is not yet in the file must not reach it when a Stop admitted since
        `epoch` has voided its command. The same check `commit` makes under the writer's lock, taken under `lock` alone, so a write that
        does not hold the writer's lock (the store write runs outside it, #230) is refused before it starts. Raises ValueError (the Stop's words)."""
        with self.lock:
            (self.trim_check if trim else self.check)(epoch)

    def commit(self, epoch: int | None, writer_lock, write: Callable[[], Any], *, trim: bool = False) -> Any:
        """THE one helper every machine-state write admitted under Stop count `epoch` goes through (calwrites zero/restore/current/trim,
        caltrim, rezero's round, Follow). It takes `writer_lock` itself, then
        the admission lock S briefly for the Stop check (`trim`: the trim's check, freeze included), then RELEASES S and runs `write()` to
        its end while still holding R (S is not held during the write). The writer passes its lock; it never holds the check and the write apart.

        The contract, one for every calibration writer (#196 zero.apply, #207 re-zero, #209/#212 trim undo, #262/#264 current and trim): a
        writer checks its Stop count before any durable write that happens outside R (`precheck`), and again here at its publish. A Stop
        admitted between the writer's check and its publish voids the write: the writer undoes it exactly (its rollback, a store write of its
        own), and the caller is refused with a reason that says the Stop voided it. A Stop admitted after the publish acts on the published
        state: the Stop's hold waits for R. Whatever is written is therefore either published and settled by the Stop, or undone and refused.

        A long job (a vision calibration, a fit, a record) checks `epoch` before each atomic write, and a Stop cancels it (caljobs.stop).
        Lock order R -> S (the one allowed here); the store's CAL lock is taken inside `write` (CAL -> S is the other allowed order)."""
        with writer_lock:
            with self.lock:
                (self.trim_check if trim else self.check)(epoch)
            return write()

    def follow_on(self, set_follow, who, client, epoch: int | None) -> None:
        """Vision Follow turned on (calrun.vision.follow): the Stop check and the on in one critical section under `lock`, the lock the Stop's
        close takes (the order S -> V: set_follow takes V inside it). Refused while the daemon's freeze holds the trim (mirrored into the
        host; the daemon thaws it on the next motion). The section is an in-memory flag: no I/O under `lock`."""
        with self.lock:
            self.check(epoch)
            if self._trim.frozen():
                raise ValueError(
                    "calrun.vision.follow: a Stop, or zeros that fit no pose, froze the trim: a new drive must start before Follow can turn on"
                )
            set_follow(True, who, client)
