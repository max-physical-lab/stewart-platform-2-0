"""The CAN buses between the G474 and the drives (docs/hardware/controller-g474.md
§0, §3, §4): two FDCAN instances, each through a VP230 to three SERVO42D at
500 kbps, classic frames, standard IDs (the bench wiring, 2026-11-24). What a frame costs and when it gets
there; the drives' side (one frame served per tick, C1) is hw/drive.py.

A frame takes its exact length on the wire (frame_bits): the bits SOF..CRC with the stuff bits the
standard inserts (after five alike, one of the opposite level, ISO 11898-1), then the CRC delimiter,
ACK slot and delimiter, EOF and the intermission, 13 bits none of them stuffed. This is the count the G474
takes on receive (firmware/g474/core/fw_canbits.c; tests/test_g474c_canbits.py checks the two on the same
frames). Each bus sends its frames one after another in the order queued (TX FIFO mode, §4: no reorder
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

import numba
import numpy as np

from source.jitcache import fresh

fresh(__file__)  # frame_bits' kernel below

CAN_BIT_RATE = 500e3  # bit/s
BUSES = ((0, 1, 2), (3, 4, 5))  # legs on bus 0 (FDCAN2: drive IDs 1-3) and bus 1 (FDCAN1: IDs 4-6), §0
TAIL_BITS = 1 + 2 + 7 + 3  # CRC delimiter, ACK slot and delimiter, EOF, intermission: none stuffed


@numba.njit(cache=True)
def _count(ident: int, data: np.ndarray) -> int:
    """frame_bits' count: the bits SOF..CRC with the stuffing rule applied, then TAIL_BITS. The steps are the pure-Python
    reference's (tests/test_canbits_kernel.py keeps it and checks this on random frames): the same integers, numba instead of
    ~110 Python iterations a frame (17.6 µs; 7.5 % of the emulator's wall time, 3409 frames per sim-second)."""
    n_data = data.shape[0]
    bits = np.zeros(1 + 11 + 3 + 4 + 8 * n_data + 15, np.int64)  # SOF 0, then the id, RTR IDE r0 (0), DLC, data, CRC
    k = 1
    for i in range(10, -1, -1):
        bits[k] = (ident >> i) & 1
        k += 1
    k += 3
    for i in range(3, -1, -1):
        bits[k] = (n_data >> i) & 1
        k += 1
    for j in range(n_data):
        for i in range(7, -1, -1):
            bits[k] = (np.int64(data[j]) >> i) & 1
            k += 1
    crc = 0  # CRC-15 (x^15 + x^14 + x^10 + x^8 + x^7 + x^4 + x^3 + 1) over the unstuffed bits
    for j in range(k):
        top = ((crc >> 14) & 1) ^ bits[j]
        crc = (crc << 1) & 0x7FFF
        if top:
            crc ^= 0x4599
    for i in range(14, -1, -1):
        bits[k] = (crc >> i) & 1
        k += 1
    n, last, run = (
        0,
        -1,
        0,
    )  # stuffed length: a bit of the opposite level after every five alike; the stuff bit counts toward the next run
    for j in range(k):
        b = bits[j]
        n += 1
        if b == last:
            run += 1
        else:
            last, run = b, 1
        if run == 5:
            n += 1
            last, run = 1 - b, 1
    return n + TAIL_BITS


def frame_bits(ident: int, data: bytes) -> int:
    """Bits a classic frame with a standard 11-bit id and these data bytes (DLC = len(data), 0..8) occupies on the wire,
    stuff bits included, from SOF through the intermission."""
    if not (0 <= ident < 0x800 and len(data) <= 8):
        raise ValueError(
            f"a standard CAN frame: id < 0x800 and at most 8 data bytes (got {ident:#x}, {len(data)} bytes)"
        )
    return _count(ident, np.frombuffer(bytes(data), np.uint8))


def frame_time(ident: int, data: bytes) -> float:
    """s on the wire for the frame (frame_bits at CAN_BIT_RATE)."""
    return frame_bits(ident, data) / CAN_BIT_RATE


def min_frame_time(nbytes: int) -> float:
    """s: the least any classic frame of n data bytes takes (its bits unstuffed: 47 + 8n); stuffing only adds to it."""
    return (47 + 8 * nbytes) / CAN_BIT_RATE


class Bus:
    """One FDCAN + VP230 + its drives' wire."""

    def __init__(self, legs: tuple):
        self.legs = legs
        self.free = 0.0  # s: the wire is busy until then
        self.flight: deque = deque()  # (t arrives, fn(t)) in order
        self.next = math.inf  # s: the first frame in flight arrives then (nothing to do on a step before it)
        self.bits = 0.0  # s of wire time used (the bus load: bits / elapsed)

    def send(self, t: float, ident: int, data: bytes, fn) -> float:
        """Queue the frame (ident, data) at t; fn(t_arrival) when its last bit is on the wire. -> arrival."""
        start = max(t, self.free)
        dt = frame_time(ident, data)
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


def buses(groups: tuple = BUSES) -> list[Bus]:
    """`groups`: the legs on each bus."""
    return [Bus(legs) for legs in groups]
