"""Whether the live session runs (host/live.py, host/clock.py).

Two independent reasons stop it: nobody watching (`watched` false: no page
connected, host/server.py) and the user's Pause (`paused`: a sim command,
{type: sim, action: pause, on}; every page sees it, frames and hello
`sim.paused`). Stopped, the session thread parks on an Event (no wake-ups:
~0 CPU), no simulated time passes and no frames go out; a way out being
certified off the thread (host/certify.py) parks at its next sample. The
state stays as it is: opening the gate continues from it at once, no
rebuild. `close()` opens it for good (the session is stopping: whatever
waits must see that)."""

from __future__ import annotations

import threading


class Gate:
    def __init__(self, watched: bool = True):
        self._open = threading.Event()
        self._lock = threading.Lock()
        self.watched, self.paused, self.closed = watched, False, False
        self._sync()

    def _sync(self) -> None:
        with self._lock:
            if self.closed or (self.watched and not self.paused):
                self._open.set()
            else:
                self._open.clear()

    def watch(self, on: bool) -> None:
        self.watched = on
        self._sync()

    def pause(self, on: bool) -> None:
        self.paused = on
        self._sync()

    def close(self) -> None:
        self.closed = True
        self._sync()

    @property
    def open(self) -> bool:
        return self._open.is_set()

    def wait(self) -> None:
        """Until it opens (at once if it is)."""
        self._open.wait()

    def hold(self) -> bool:
        """For a walk's `cancelled` check: parks while the gate is shut; never cancels (False)."""
        self._open.wait()
        return False
