"""The Stop admission of the served machine (host/served/reallive.py mixes it in): the admitted epoch, the check a start makes under the lock,
the admission guard for a Follow turned on, and the Stop's freeze of the trim and Follow (closed FIRST, then the epoch is bumped)."""

from __future__ import annotations

from contextlib import nullcontext
from typing import Any

POWER_STOP = ("power", "stop")  # the key of the power Stop (verbs.rows): a power Stop holds a pending token until its state is applied
PENDING_WHY = "a Stop is still being applied: the machine is stopping; send it again once it has stopped"


class StopGate:
    """The Stop bookkeeping `RealLive` keeps: `_stop_epoch`, `_stops` (the admission lock), `_stop_tokens`, `vision`, `session`."""

    _stop_epoch: int
    _stops: Any
    _cmd: Any
    _admitted: dict
    _stop_queue: Any
    _run: Any
    policy: Any
    vision: Any
    session: Any
    _stop_tokens: int = 0  # the power Stops admitted and not yet applied, under `_stops` (a token per Stop call, given back when its state is applied)

    def stop_pending(self) -> bool:
        """A crank power Stop is admitted but its state is not applied yet: a driving command is refused (`admit`)."""
        return self._stop_tokens > 0

    def take_stop_token(self) -> None:
        """A pending token for a Stop's state that is handed on (a busy lock's thread, powerverb): given back by `give_stop_token`."""
        with self._stops:
            self._stop_tokens += 1

    def give_stop_token(self) -> None:
        with self._stops:
            self._stop_tokens -= 1

    def admit(self, msg: dict, key, kind, is_stop: bool) -> str | None:
        """A command's admission (RealLive.command), under the admission lock: a driving command is refused while a power Stop is pending (its
        token is taken with the Stop's epoch bump, so a drive checked before the Stop cannot be admitted after it: round 9 BLOCK 2); a Stop closes
        Follow and freezes the trim FIRST, then bumps the epoch (a power Stop takes its token with the bump). Returns the refusal's words, or None
        when admitted (`_admitted` holds its epoch)."""
        runner = getattr(getattr(self, "session", None), "runner", None)  # a Stop's freeze is written under the runner's lock, where a drive's
        # install thaws the trim: the order is the runner's, then the admission's (round 9 nit 5; caltrim takes the same order)
        with (runner.lock if is_stop and runner is not None else nullcontext()), self._stops:
            if not is_stop and self._stop_tokens > 0 and msg.get("type") in self.policy.drives:
                return PENDING_WHY
            if is_stop:
                self._stop_everything_trim()  # (the Follow close and the freeze FIRST, then the epoch: a camera batch that sees the new epoch sees Follow closed too)
                self._stop_epoch += 1
                if kind == POWER_STOP:
                    self._stop_tokens += 1
            self._admitted[key] = self._stop_epoch
        return None

    def follow_on(self, set_follow, who, client) -> None:
        """Vision Follow turned on (calrun.vision.follow, under the admission lock: admission_guard): refused while a Stop's freeze holds the trim.
        A Stop closes Follow and freezes the trim together, so a Follow on after it waits for a new drive's install to thaw the trim (round 9
        decision 4): the freeze and Follow never disagree."""
        if self.session.host.trim_frozen:
            raise ValueError("calrun.vision.follow: a Stop froze the trim: a new drive must start before Follow can turn on")
        set_follow(True, who, client)

    def _submit_stop(self, kind, page, msg: dict) -> None:
        """A Stop's call on the StopQueue. The caller holds the power Stop's pending token (taken with its admission in `admit`, or for a re-sent
        Stop in _commands); a Stop that joins a waiting call of its kind gives its own back at once (that call's one run gives back the one it holds)."""
        if not self._stop_queue.submit(kind, page, msg) and kind == POWER_STOP:
            self.give_stop_token()

    def _run_stop(self, msg) -> str | None:
        """The StopQueue's run of one Stop call: `_run`, then a power Stop's token given back (its state is applied by then, or handed to the
        thread powerverb starts for a busy lock, which gives its own back)."""
        try:
            return self._run(None, msg)
        finally:
            if self.policy.key(msg) == POWER_STOP:
                self.give_stop_token()

    def _stop_everything_trim(self) -> None:
        """A Stop closes Vision Follow and freezes the host's trim where it is (host.py _retrim): a Stop holds everything. The freeze is
        cleared only by a new drive's install (RealLive.drive, RealLive.start_trial, as their last step); the Stop's trailing hold
        (`hold(stopped=True)`) sets it again, and every other hold leaves it as it is (round 9 decision 4)."""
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
