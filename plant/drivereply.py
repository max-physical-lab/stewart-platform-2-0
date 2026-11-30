"""A SERVO42D's frames that reply (plant/drive.py Drive, a mixin of it): a
read request, answered REPLY_PROC after the tick that serves it, and the
settings that reply (0x9D written to flash, 0x98; 0x00 reads 0x9D back).
The timing constants are the bench's (docs/hardware/servo42d-model.md)."""

from __future__ import annotations

import heapq
from collections.abc import Callable
from typing import TYPE_CHECKING

from plant.can import frame_time

SERVICE = 0.65e-3  # s, median reply: when a non-motion command acts (id3 §3)
WRITE = 5.4e-3 - SERVICE  # s, a 0x9D write served → replied: its send → reply 5.4 ms (§1) less 0.65 (ASSUMED split)
REPLY_PROC = 0.55e-3 - frame_time(2) - frame_time(8)  # s (0.167), a read served → its reply on the wire: the least round trip (id3 §3) less both wires (ASSUMED: all of it after the tick)


class Replies:
    clock: tuple[float, float] | None  # Drive's (declared, not set: Drive.__init__ sets them)
    served: float
    busy: float
    heard: float
    n: int
    queue: list
    stall_err: float
    stall_time: float
    silence: float
    if TYPE_CHECKING:
        def _send(self, t: float, delay: float, fn: Callable, f5: bool = False) -> None: ...

    def request(self, t: float, fn) -> None:
        """A read request arriving at t: fn(t served) when the drive answers
        (reads it then: read_pos, read_abs, read_err, tripped, enabled).
        Lumped: answered at once."""
        if self.clock:
            def run(th):
                done = self.served + REPLY_PROC
                self.n += 1
                heapq.heappush(self.queue, (done, self.n, False, lambda th: fn(done)))
            self._send(t, 0.0, run)
        else:
            self.heard = max(self.heard, t + SERVICE)
            fn(t)

    def set_stall(self, t: float, err: float, time: float, fn=None) -> None:
        """0x9D write (motor rad, s; 0 turns it off): the drive's own flash.
        fn(t of its reply), WRITE after it is served."""
        def act():
            self.stall_err, self.stall_time = err, time
        self._write(t, act, WRITE, fn)

    def set_silence(self, t: float, silence: float, fn=None) -> None:
        """0x98 (s; 0 turns it off): fn(t of its reply)."""
        def act():
            self.silence = silence
        self._write(t, act, 0.0, fn)

    def stall_config(self) -> tuple[float, float]:
        """0x00 of 0x9D, a read: what 0x9D holds (motor rad, s)."""
        return self.stall_err, self.stall_time

    def _write(self, t: float, act, takes: float, fn) -> None:
        """A setting that replies: act() when served, the reply `takes` later,
        the drive serving nothing meanwhile (frames queue). Lumped: acts
        SERVICE after t, replied at once (as a read)."""
        fn = fn or (lambda tr: None)
        if not self.clock:
            self._send(t, SERVICE, lambda th: act())
            fn(t)
            return

        def run(th):
            act()
            if not takes:
                fn(self.served)
                return
            done = self.busy = self.served + takes
            self.n += 1
            heapq.heappush(self.queue, (done, self.n, False, lambda th: fn(done)))
        self._send(t, 0.0, run)
