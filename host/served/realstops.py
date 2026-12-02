"""The served machine's Stops (host/served/reallive.py): each runs at once on a thread of its own, and the commands behind it wait.

A Stop is answered by its outcome, not its arrival. A Stop of a kind that is already waiting (not yet taken by the thread) or running joins
that call, and its page gets the same answer. So a flood of one kind costs at most one waiting call and one running call, each of which may
wait the G474's reply (REPLY_TIMEOUT), and every page that sent one is answered. A Stop of another kind (the E-stop beside a script's Stop)
is never folded into it: it queues behind and runs in order."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any


class _Call:
    __slots__ = ("key", "msg", "pages")

    def __init__(self, key: Any, msg: dict, page: Any):
        self.key, self.msg, self.pages = key, msg, [page]


class StopQueue:
    """`run(msg)` -> the refusal's words, or None when it went (it does not answer); `answer(page, msg, why)` says a refusal to its page;
    `start(fn)` runs fn on a thread of its own (the session's guard)."""

    def __init__(self, run: Callable[[dict], str | None], answer: Callable[[Any, dict, str], None], start: Callable[[Callable[[], None]], None]):
        self._run, self._answer, self._start = run, answer, start
        self._lock = threading.Lock()
        self._waiting: list[_Call] = []  # not yet taken by the thread, in order
        self._running: _Call | None = None
        self._busy = False  # a thread runs the batch (it ends when nothing waits)

    def submit(self, key: Any, page: Any, msg: dict) -> None:
        """Queues a Stop of kind `key` for `page` (None: nobody to tell), or joins the call of that kind that is waiting or running."""
        with self._lock:
            for call in (*self._waiting, self._running):
                if call is not None and call.key == key:
                    call.pages.append(page)  # the same outcome as that call's
                    return
            self._waiting.append(_Call(key, msg, page))
            if self._busy:
                return
            self._busy = True
        self._start(self._loop)

    def _loop(self) -> None:
        while True:
            with self._lock:
                if not self._waiting:
                    self._busy = False
                    return
                call = self._running = self._waiting.pop(0)
            why = self._run(call.msg)
            with self._lock:  # (a page that joins the call now is answered below; a later one starts a new call)
                pages, self._running = call.pages, None
            if why is not None:
                for page in pages:
                    if page is not None:
                        self._answer(page, call.msg, why)
