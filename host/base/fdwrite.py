"""A bounded write to a file descriptor: the one writer both the real port's transport and the emulator's pty
(host/emu/ptyio.py) use, so a pipe that stops taking bytes is a `LinkClosed` within a budget, never a write that hangs the tick."""

from __future__ import annotations

import os
import select
import time

from host.base.linkvocab import LinkClosed

WRITE_TIMEOUT = 0.005  # s a write may wait for the pipe (the emulator's pty, and anything not the real port): the tick is 1.25 ms, a CDC write
# is ~0.1 ms there. The real port is the daemon's (rtcore serial_io.rs: its silence bound is LINK_TIMEOUT_S, 50 ms). Real-port writes (32 link records, 3,625 writes over 2 ms): p50 2.8,
# p90 6.2, p99 16.6 ms; 516 over 5 ms and 1 over 80 ms (max 170 ms): a 5 ms budget would refuse latency, not a dead link. The 5 ms itself has no
# derivation: pty write times are unmeasured.


def write_within(fd: int, data, budget: float, name: str) -> None:
    """All of `data` to `fd`, LinkClosed ("write stuck") once the fd has taken none of what is left for `budget` s. The deadline is judged only
    by asking the fd: after any wait past it (this thread not run: a process stall, #342) the fd is still asked once with no wait, so bytes it
    takes then are a late write, not a dead link. A fd that says ready and then would block (a pty under load) is asked again until the deadline."""
    view = memoryview(data)
    deadline = time.monotonic() + budget
    try:
        while view:
            _, ready, _ = select.select([], [fd], [], max(deadline - time.monotonic(), 0.0))
            if not ready:
                raise LinkClosed(
                    f"{name}: write stuck ({len(view)} of {len(data)} bytes not taken in {1e3 * budget:.0f} ms)"
                )
            try:
                view = view[os.write(fd, view) :]
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise LinkClosed(
                        f"{name}: write stuck ({len(view)} of {len(data)} bytes would block past {1e3 * budget:.0f} ms)"
                    ) from None
    except LinkClosed:
        raise
    except (OSError, ValueError, TypeError) as e:  # (TypeError: a fd of None; ValueError: a negative one)
        raise LinkClosed(f"{name}: {e}") from e
