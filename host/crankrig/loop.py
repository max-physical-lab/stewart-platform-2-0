"""The crank-level rig's loop: `Engine.host_tick()` at HZ on its own guarded thread, under `lock` (the verbs take the same lock between ticks).

A companion of RealLive (start/stop, host/reallive.py): started with the session's threads, stopped before the drives are told stop
(the engine's do_stop runs in `stop()`), so the drives are never left to a loop that has gone. A tick that raises ends the loop and
reports through `on_fail` (RealLive's _die: a fatal error to the pages), the drives braked first."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

from .engine import HZ, Engine


class LegsLoop:
    def __init__(self, engine: Engine, on_fail: Callable[[str], None], hz: float = HZ):
        self.eng, self.on_fail, self.hz = engine, on_fail, hz
        self.lock = threading.RLock()  # the tick and the verbs (one at a time: a verb sees the state between two ticks)
        self.failed: str | None = None
        self._halt = threading.Event()
        self._thread = threading.Thread(target=self._run, name="crank-loop", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def _run(self) -> None:
        period = 1.0 / self.hz
        last = time.monotonic()
        next_at = last
        while not self._halt.is_set():
            now = time.monotonic()
            self.eng.loop.observe(now - last)
            last = now
            try:
                with self.lock:
                    st = self.eng.m.status()
                    self.eng.m.send(self.eng.host_tick(self.eng.clock.now(), st), self.eng.clock.now())
            except Exception as e:  # noqa: BLE001 (any failure ends the rig: braked, reported)
                self.failed = f"crank loop: {type(e).__name__}: {e}"
                with self.lock:
                    try:
                        self.eng.do_stop(self.failed)
                    except Exception:  # noqa: BLE001 (the drives are told stop by the session's close as well)
                        pass
                self.on_fail(self.failed)
                return
            next_at += period
            wait = next_at - time.monotonic()
            if wait < -period:  # (behind by more than a period: start again from now, the overrun is counted)
                next_at = time.monotonic()
            elif wait > 0:
                self._halt.wait(wait)

    def stop(self) -> None:
        """Stop the loop and brake the machine (braked and holding, never released)."""
        self._halt.set()
        if self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(2.0)
        with self.lock:
            if self.eng.c is not None or self.eng.ramp is not None or self.eng.run_live():
                self.eng.do_stop("the rig is closing")
