"""The served machine's Stop admission (host/served/reallive.py owns one, `RealLive.stops`): the Stop count, the pending Stop tokens and the
epochs of the admitted commands, under one lock (`lock`, the admission lock), and a Stop's two effects at admission (the trim's freeze and
Follow's close), made through the `trim` collaborator the session gives. It reads no other state and takes no other lock except one: the Stop's
Follow close (TrimFreeze.close_and_freeze -> vision.set_follow -> the Follow's lock V) runs under `lock`, so the order is S -> V (never V -> S).
A caller that holds the engine's or the runner's lock takes `lock` inside it, never the reverse (round 11 doc fix; order R->S, CAL->S, S->V)."""

from __future__ import annotations

import threading
from typing import Any, Callable, Protocol

from host.served.realstops import StopQueue
from host.session.host import FreezeCell

STOPPED_DURING_WRITE = "a Stop came during the write: the write is rolled back, nothing is kept"
PENDING_WHY = "a Stop is still being applied: the machine is stopping; send it again once it has stopped"


class Trim(Protocol):
    """The trim's side of a Stop: closed and frozen at admission, thawed by a new drive's install, read by Follow's on."""

    def close_and_freeze(self) -> None: ...

    def thaw(self) -> None: ...

    def frozen(self) -> bool: ...


class TrimFreeze:
    """The trim's side of a Stop (stopadmission.Trim): Follow is closed and the host's trim frozen where it is, at a Stop's admission (under the
    admission lock); a new drive's install thaws the trim. The session's fields are read here, not in the admission."""

    def __init__(self, live):
        self._live = live

    def close_and_freeze(self) -> None:
        vision, session = self._live.vision, self._live.session  # None: no vision calibration, no session up
        if vision is not None:
            vision.set_follow(False)
        if session is not None:
            session.host.trim_frozen = True

    def thaw(self) -> None:
        session = self._live.session  # None while no session is up (as close_and_freeze)
        if session is not None:
            session.host.trim_frozen = False

    def frozen(self) -> bool:
        session = self._live.session
        return session is not None and session.host.trim_frozen


class StopAdmission:
    """`epoch`: the Stops admitted so far. `tokens`: the Stops admitted and not yet applied (a token per Stop call, given back when its state is
    applied); a driving command is refused while any is pending. `admitted`: id(msg) -> the epoch a queued command was admitted under."""

    def __init__(self, trim: Trim, run: Callable[[dict], str | None], answer: Callable[[Any, dict, str], None], start: Callable[[Callable[[], None]], None], cancel: Callable[[], None] | None = None):
        self.lock = threading.Lock()  # the admission lock: every field below is read and written under it
        self._cancel = cancel  # a Stop's cancel of the calibration jobs under way (after its run; under no lock: see run_stop)
        self.freeze = FreezeCell()  # the trim's freeze: one cell for the served machine, bound into each session it opens (bind)
        self.epoch = 0
        self.tokens = 0
        self.admitted: dict[int, int] = {}
        self._trim = trim
        self.queue = StopQueue(run=self.run_stop, answer=answer, start=start)  # the Stops' calls: each run gives its token back
        self._run = run

    def bind(self, session) -> None:
        """A session this served machine opens (its start, a demote, an adopt) shares the machine's freeze cell: the freeze outlives the session
        (round 12 #145). No session (RealLive starts with none while none is up), or one without a host (host None), has none to bind."""
        host = None if session is None else session.host
        if host is not None:
            self.freeze.value = self.freeze.value or host.trim_frozen  # (a freeze the session already holds is kept: a bind never thaws)
            host.freeze = self.freeze

    def submit_stop(self, kind: Any, page: Any, msg: dict) -> None:
        """A Stop's call on the queue. The caller holds the Stop's token; a Stop that joins a waiting call gives its own back at once."""
        if not self.queue.submit(kind, page, msg):
            self.give_token()

    def run_stop(self, msg: dict) -> str | None:
        """One Stop call's run (the machine is stopped by it), then the calibration jobs under way are cancelled (`cancel`: a child process
        killed, off the critical path: no lock is held and the admission never waits for it), then its token is given back."""
        try:
            return self._run(msg)
        finally:
            try:
                if self._cancel is not None:
                    self._cancel()
            finally:
                self.give_token()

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
        checked before the Stop cannot be admitted after it: round 9 BLOCK 2). A Stop closes Follow and freezes the trim FIRST, then bumps the
        epoch and takes its token; the token and the bump happen even when the close raises (round 10 B6: a Stop never disappears). Returns the
        refusal's words, or None when admitted (`admitted` holds its epoch)."""
        with self.lock:
            if not is_stop and self.tokens > 0 and msg.get("type") in drives:
                return PENDING_WHY
            if is_stop:
                try:
                    self._trim.close_and_freeze()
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

    def check(self, epoch: int | None) -> None:
        """A mode certified since the Stop count was `epoch` (taken before the certification): ValueError if a Stop came since, even one
        followed by an Enable (DV6). None: nothing to check. Callers hold the tick's lock, where the mode is installed."""
        if epoch is not None and epoch != self.epoch:
            raise ValueError("not run: a Stop came while it was certified")

    def trim_check(self, epoch: int | None) -> None:
        """The Stop check of every trim, on both rigs (host/calrun/caltrim.py, host/calrun/calwrites.py): `check`, and a trim a Stop froze is
        refused (ValueError) until a new drive's install thaws it (round 9 decision 4). Callers hold `lock` (the admission lock), where the
        freeze is written; one check, so the platform and the crank rig cannot disagree about it (round 11 #136)."""
        self.check(epoch)
        if self._trim.frozen():
            raise ValueError("calrun.trim: a Stop froze the trim: a new drive must start before a trim moves a leg")

    def commit(self, epoch: int | None, write: Callable[[], Any], rollback: Callable[[Any], None], *, trim: bool = False) -> Any:
        """THE one helper every machine-state write admitted under Stop count `epoch` goes through (calwrites zero/restore/current/trim,
        caltrim, the vision job, Follow). Optimistic, so the admission lock is never held across I/O or another lock: the Stop check under
        `lock` (`trim`: the trim's check, freeze included), then `write()` under the WRITER's own lock only (the runner's, the engine's, CAL),
        then the Stop check again. A Stop admitted during the write is seen by that second check: `rollback(written)` undoes the write (the
        caller's lock still held), and ValueError says nothing was kept. A Stop admitted after the second check finds the write already
        made, and its run waits for the writer's lock, so it cannot interleave with the write. Callers hold their own lock first (order R->S,
        CAL->S, eng->S); nothing takes a lock under `lock` (its only other lock is V, inside follow's check)."""
        with self.lock:
            (self.trim_check if trim else self.check)(epoch)
        written = write()
        with self.lock:
            stopped = epoch is not None and self.epoch != epoch
        if stopped:
            rollback(written)
            raise ValueError(STOPPED_DURING_WRITE)
        return written

    def follow_on(self, set_follow, who, client, epoch: int | None) -> None:
        """Vision Follow turned on (calrun.vision.follow, through `commit`): refused while a Stop's freeze holds the trim (round 9 decision 4:
        a Follow on after a Stop waits for a new drive's install to thaw the trim). A Stop admitted while Follow turns on is seen by `commit`,
        which turns it off again."""

        def on() -> None:
            with self.lock:
                if self._trim.frozen():
                    raise ValueError("calrun.vision.follow: a Stop froze the trim: a new drive must start before Follow can turn on")
            set_follow(True, who, client)

        self.commit(epoch, on, lambda _: set_follow(False, who, client))

    def thaw_if_no_stop(self, epoch: int) -> None:
        """A drive's install (drive, start_trial) thaws the trim only if no Stop was admitted since `epoch` (the Stop count the start checked)
        and none is pending: the freeze is written under `lock` alone, so this check and the Stop's freeze are ordered by it. The caller holds
        the runner's lock, or the crank rig's engine lock (order: runner or engine, then `lock`). The Stop's admission never takes either lock; a Stop's run does (realscripts.stop, powerverb, scriptverb.stop_script)."""
        with self.lock:
            if self.tokens == 0 and self.epoch == epoch:
                self._trim.thaw()
