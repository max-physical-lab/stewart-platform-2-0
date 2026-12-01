"""The CAN buses between the G474 and the drives (docs/hardware/controller-g474.md
§0, §3, §4): two FDCAN instances, each through a VP230 to three SERVO42D at
500 kbps, classic frames, standard IDs (the bench wiring, 2026-11-24). What a frame costs and when it gets
there; the drives' side (one frame served per tick, C1) is hw/drive.py.

A frame of n data bytes takes (47 + 8n) bits plus ~10 % stuffing (§3): an
8-byte F5 0.244 ms, a 2-byte read request 0.139 ms. Each bus sends its
frames one after another in the order queued (TX FIFO mode, §4: no reorder
by ID); replies from the drives take the same wire back. The two buses
run side by side: a drive's frame waits only for its own bus.

Not modeled: arbitration between a drive's reply and the G474's next frame
(the reply goes first if both are ready: here, whichever was queued first),
error frames, bus-off (§4: none happen in the simulation), the VP230's
~35 ns loop delay.
"""

from __future__ import annotations

import math
from collections import deque

CAN_BIT_RATE = 500e3  # bit/s
STUFF = 1.1  # bit stuffing, ~10 %
BUSES = ((0, 1, 2), (3, 4, 5))  # legs on bus 0 (FDCAN2: drive IDs 1-3) and bus 1 (FDCAN1: IDs 4-6), §0


def frame_time(nbytes: int) -> float:
    """s on the wire for a classic frame with n data bytes (incl. interframe space)."""
    return (47 + 8 * nbytes) * STUFF / CAN_BIT_RATE


F5_TX = frame_time(8)


class Bus:
    """One FDCAN + VP230 + its three drives' wire."""

    def __init__(self, legs: tuple):
        self.legs = legs
        self.free = 0.0  # s: the wire is busy until then
        self.flight: deque = deque()  # (t arrives, fn(t)) in order
        self.next = math.inf  # s: the first frame in flight arrives then (nothing to do on a step before it)
        self.bits = 0.0  # s of wire time used (the bus load: bits / elapsed)

    def send(self, t: float, nbytes: int, fn) -> float:
        """Queue a frame at t; fn(t_arrival) when its last bit is on the wire. -> arrival."""
        start = max(t, self.free)
        dt = frame_time(nbytes)
        self.free = start + dt
        self.bits += dt
        self.flight.append((self.free, fn))
        self.next = min(self.next, self.free)
        return self.free

    def step(self, t: float) -> None:
        """Deliver every frame whose last bit is in by t."""
        while self.flight and self.flight[0][0] <= t:
            ta, fn = self.flight.popleft()
            fn(ta)
        self.next = self.flight[0][0] if self.flight else math.inf


def buses() -> list[Bus]:
    return [Bus(legs) for legs in BUSES]
