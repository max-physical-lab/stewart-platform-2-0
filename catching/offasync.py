"""The "calls" worker (catching/offwire.py) without waiting: a call sent at a tick, its answer taken at a later one.

The real machine's ticks are the wall clock's (catching/offtick.py "wall"): a tick cannot wait out a fit's round trip
(host/retlearn.py: 5–40 ms) the way "proc" and "model" do. `call_async` sends and returns a `Pending` at once; the tick
asks `ready()` each tick and takes `result()` when it is. The pipe is the worker's one conversation (offwire.call holds
_CALLS for a message and its answer): a Pending holds it until its answer is taken, so a call meanwhile (the server's
prestart warming the worker) is refused (None: try again at a later tick), never interleaved, never waited for here.
A dead worker is an answer too: ready() is True and result() raises WorkerError, which the tick counts, not raises.
"""

from __future__ import annotations

import time

from .offwire import _CALLS, WorkerError, worker


class Pending:
    """A call out on the "calls" worker: `ready()` polls (never blocks), `result()` -> (its result, its wall time there)."""

    def __init__(self, conn):
        self.conn, self.t0, self.rtt, self._msg, self._dead = conn, time.perf_counter(), None, None, None

    def ready(self) -> bool:
        if self._msg is not None or self._dead is not None:
            return True
        try:
            if not self.conn.poll(0):
                return False
            self._msg = self.conn.recv()
        except (EOFError, OSError) as e:
            self._dead = f"the 'calls' worker is gone ({type(e).__name__})"
        self.rtt = time.perf_counter() - self.t0
        _CALLS.release()  # (the pipe's conversation is over: answered, or the worker gone)
        return True

    def result(self) -> tuple:
        if not self.ready():
            raise RuntimeError("catching/offasync.py: result() before ready()")
        if self._dead is not None:
            raise WorkerError(self._dead)
        msg = self._msg
        if isinstance(msg, tuple) and msg and msg[0] == "error":
            raise WorkerError(f"the 'calls' worker failed:\n{msg[1]}")
        assert isinstance(msg, tuple)
        return msg


def call_async(fn, args: tuple) -> Pending | None:
    """fn(*args) sent to the "calls" worker (started if it is not: the server prestarts it); None when its pipe is busy."""
    if not _CALLS.acquire(blocking=False):
        return None
    try:
        conn = worker("calls")
        conn.send((fn, args))
    except (EOFError, OSError):  # died since it was asked after: started anew at the next call (offwire.worker)
        _CALLS.release()
        return None
    except BaseException:
        _CALLS.release()
        raise
    return Pending(conn)
