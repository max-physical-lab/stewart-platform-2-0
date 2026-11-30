"""The served machine's Stop (host/served/reallive.py): a Stop runs on a thread of its own at once, so an Enable waiting for its reply never
delays it. While one waits for its REPLY (up to REPLY_TIMEOUT) the Stops that come after wait for the run after it, all together: a burst
of Stops is two sends at most, and each page is told the answer that run got. A mixin: RealLive owns the state (_stops, _stopping, ...)."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from . import realcmd


class Stops:
    # the state RealLive owns (declared for the type checker; set in RealLive.__init__)
    _stops: threading.Lock
    _stopping: bool
    _stop_waiting: list
    _guarded: Callable[[Callable[[], None], str], Callable[[], None]]
    _run: Callable[[Any, Any], str | None]
    _out: Callable[[dict], None]

    def _stop_soon(self, page, msg) -> None:
        with self._stops:
            self._stop_waiting.append((page, msg))
            if self._stopping:
                return
            self._stopping = True
        threading.Thread(target=self._guarded(self._stop_loop, "stop"), name="real-stop", daemon=True).start()

    def _stop_loop(self) -> None:
        while True:
            with self._stops:
                batch, self._stop_waiting = self._stop_waiting, []
                if not batch:
                    self._stopping = False
                    return
            why = self._run(*batch[0])  # one send for the batch; the page of each other Stop is told what this one was (nothing: it went)
            for page, msg in batch[1:]:
                if why is not None and page is not None:
                    self._out(realcmd.refused(msg, why, page))
