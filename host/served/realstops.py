"""The served machine's Stops (host/served/reallive.py): each runs at once on a thread of its own, and the commands behind it wait.

A Stop joins only a call of its kind that is still waiting (not yet taken by the thread): that call has not run its check, so it runs
after anything admitted before the join and stops it. A Stop that arrives while a call of its kind runs starts a call of its own, the
one waiting one, which runs next: it runs its own check and hold after that call, so a drive admitted in between is stopped by it. (A
join to the running call would answer the Stop with that call's outcome while the drive it did not see keeps moving.) So a flood of one
kind costs at most one waiting call and one running call, each of which may wait the G474's reply (REPLY_TIMEOUT), and every page that
sent one is answered. A Stop of another kind (the E-stop beside a script's Stop) is never folded into it: it queues behind and runs in order.

Conservative on purpose: a start admitted AFTER a Stop is not voided by it, but a power Stop's trailing hold (powerverb: `finally:
live.hold()`, after the G474's reply) still holds that start. Pinned by test_real_stop_batch."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any


class _Call:
    __slots__ = ("key", "msg", "pages")

    def __init__(self, key: Any, msg: dict, page: Any):
        self.key, self.msg, self.pages = key, msg, [(page, msg)]


class StopQueue:
    """`run(msg)` -> the refusal's words, or None when it went (it does not answer); `answer(page, msg, why)` says a refusal to its page;
    `start(fn)` runs fn on a thread of its own (the session's guard)."""

    def __init__(
        self,
        run: Callable[[dict], str | None],
        answer: Callable[[Any, dict, str], None],
        start: Callable[[Callable[[], None]], None],
        complete: Callable[[Any, dict], None] | None = None,
    ):
        self._run, self._answer, self.start_fn, self._complete = run, answer, start, complete
        self._lock = threading.Lock()
        self._waiting: list[_Call] = []  # not yet taken by the thread, in order
        self._running: _Call | None = None
        self._busy = False  # a thread runs the batch (it ends when nothing waits)

    @property
    def busy(self) -> bool:
        """True while a thread runs the batch (it ends when nothing waits)."""
        return self._busy

    @property
    def waiting(self) -> int:
        """How many calls wait, not yet taken by the thread."""
        return len(self._waiting)

    def submit(self, key: Any, page: Any, msg: dict) -> bool:
        """Queues a Stop of kind `key` for `page` (None: nobody to tell), or joins the waiting call of that kind (never the running one).
        True when it queued a call of its own; False when it joined one (the call's one run answers it too)."""
        with self._lock:
            for call in self._waiting:
                if call.key == key:
                    call.pages.append((page, msg))  # same outcome, each caller keeps its own reply id
                    return False
            self._waiting.append(_Call(key, msg, page))
            if self._busy:
                return True
            self._busy = True
        self._spawn()
        return True

    def run_here(self) -> None:
        """Runs the waiting calls on this thread, as the queue's thread does (the calls it takes; the batch ends when nothing waits)."""
        self._loop()

    def _spawn(self) -> None:
        """The batch's thread (`start`). A thread that cannot start (a resource limit) must not leave the batch busy with nothing to run it: the
        batch runs here, on the caller's thread (round 10 B4). The caller's Stop is then applied before its command returns."""
        try:
            self.start_fn(self._loop)
        except Exception:  # noqa: BLE001 no thread of its own: the waiting calls run here
            self._loop()

    def _loop(self) -> None:
        """Runs the waiting calls in order on this thread, until none waits. A call whose run raises is refused to its pages (the same as a
        refusal: a bug is not a reason to drop the Stop). Only an escape out of the drain restarts: the calls still waiting then run on a
        thread of their own, and `_busy` stays set for it. A normal return never restarts (a submit that lands after it starts its own
        loop), so two loops never run calls at once."""
        try:
            self._drain()
        except BaseException:  # noqa: BLE001 the batch must not stay busy with nothing running: the restart below owns it
            with self._lock:
                self._running = None
                more = bool(self._waiting)
                if not more:
                    self._busy = False
            if more:
                self._spawn()

    def _drain(self) -> None:
        while True:
            with self._lock:
                if not self._waiting:
                    self._busy = False
                    return
                call = self._running = self._waiting.pop(0)
            try:
                why = self._run(call.msg)
            except Exception as e:  # noqa: BLE001 a bug in the run is that call's refusal (its pages are answered below)
                why = f"{type(e).__name__}: {e}"
            with self._lock:  # (a page that sends the same kind now starts a new waiting call, answered by that one)
                pages, self._running = call.pages, None
            for page, msg in pages:
                if page is None:
                    continue
                if why is not None:
                    self._answer(page, msg, why)
                elif self._complete is not None:
                    self._complete(page, msg)
