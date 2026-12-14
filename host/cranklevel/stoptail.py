"""The I/O of a Stop the tick takes itself (#269). The tick holds the engine's lock R for its whole step, so an abnormal Stop there sets its state
under R (`Engine.stop_state`, O(1)) and hands the I/O (the G474 stop, the event-log lines, the run's end) to this worker, which runs it after R is
released. One worker per engine, first in first out: a Stop's I/O goes out in the order its state was set. Until it has gone out, the engine's
Enable is refused (`pending`), and the tick sends only the held command (never a setpoint)."""

from __future__ import annotations

import queue
import threading
from typing import Callable

Tail = Callable[[], None]

TAIL_WAIT = (
    10.0  # s a caller waits for the stop worker's queued I/O (a Stop's G474 write is ms; one blocked longer is stuck, not slow): then it fails, it never hangs
)


class TailRunner:
    def __init__(self, on_error: Callable[[Exception], None]) -> None:
        self._q: queue.SimpleQueue[Tail] = queue.SimpleQueue()
        self._lock = threading.Lock()  # guards _n and the worker's start
        self._n = 0  # the I/O submitted and not yet run
        self._idle = threading.Event()
        self._idle.set()
        self._on_error = on_error
        self._thread: threading.Thread | None = None

    @property
    def pending(self) -> bool:
        return self._n > 0

    def submit(self, tail: Tail) -> None:
        """Queue a Stop's I/O (O(1): it is never run on the caller's thread)."""
        with self._lock:
            self._n += 1
            self._idle.clear()
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="crank-stop-tail", daemon=True)
                self._thread.start()
        self._q.put(tail)

    def wait(self, timeout: float = TAIL_WAIT) -> bool:
        """Whether the queued I/O has all run (tests, and a closing session)."""
        return self._idle.wait(timeout)

    def _run(self) -> None:
        while True:
            tail = self._q.get()
            try:
                tail()
            except Exception as e:  # noqa: BLE001 a Stop's I/O never raises into the worker; it is logged and the next one runs
                self._on_error(e)
            finally:
                with self._lock:
                    self._n -= 1
                    if self._n == 0:
                        self._idle.set()
