"""The CAN buses (balance/can.py Bus, the reference) as arrays, for a plant
whose drives are a bank (balance/bank.py): an F5 on the wire is data the
plant's kernel (balance/stepper.py) delivers into its drive's RX FIFO
itself; every other frame stays a Python callback. Pure performance: the
same wire times, the same delivery order (tests/test_live_parity.py).

The firmware sends an F5 as an `F5Frame` (host/firmware.py): called, it is
the frame arriving at its drive (what a plain Bus does with it); a bank's
bus keeps its numbers instead. `BusBank(drives).views` are the buses, each
with Bus's interface.
"""

from __future__ import annotations

import math
from collections.abc import Callable

import numpy as np

from . import kernel as K
from .can import BUSES, frame_time
from .servo import RPM, f5_slew

CAP = 64  # frames in flight per bus (a few at most: two F5 per timer tick, a read and its reply)
CB, F5, ASK, REPLY = 0, 1, 2, 3  # kinds (CB, F5: balance/kernel.py's; ASK, REPLY: a read and its answer as data, balance/fwread.py)
HEAD, LEN = 0, 1  # bi columns
FREE, NEXT, BITS = 0, 1, 2  # bs columns



def _unbound(*_) -> None:
    raise RuntimeError("a REPLY delivered with no firmware bound (host/firmware.py sets on_reply)")

class F5Frame:
    """An F5 to drive `dv` (leg `i`): target (motor rad), speed (RPM), acc."""
    __slots__ = ("i", "dv", "x", "speed", "acc")

    def __init__(self, i: int, dv, x: float, speed: float, acc: int):
        self.i, self.dv, self.x, self.speed, self.acc = i, dv, x, speed, acc

    def __call__(self, ta: float) -> None:
        self.dv.f5(ta, self.x, self.speed, self.acc)


class BusBank:
    def __init__(self, drives, buses=BUSES):
        self.drives, nb = drives, len(buses)
        self.f = np.zeros((nb, CAP, 4))  # arrival, an F5's target, rad/s, slew
        self.k = np.zeros((nb, CAP, 3), np.int64)  # kind, leg, callback id
        self.i = np.zeros((nb, 2), np.int64)  # head, length
        self.s = np.zeros((nb, 3))  # free, next, bits
        self.s[:, NEXT] = math.inf
        self.cbs: dict = {}
        self.n = 0
        self.views = [BusView(self, b, legs) for b, legs in enumerate(buses)]
        self.bus_of = np.full(len(drives), -1, np.int64)  # each drive's bus
        for b, legs in enumerate(buses):
            self.bus_of[list(legs)] = b
        self.on_reply: Callable[..., None] = _unbound  # the firmware's handler of a REPLY delivered here (host/fwreads.py _replied)
        drives.wires = self  # the plant's kernel delivers its F5s


class BusView:
    """Bus b of a bank, with Bus's interface (balance/can.py)."""

    def __init__(self, bank: BusBank, b: int, legs: tuple):
        self.bank, self.b, self.legs = bank, b, legs

    @property
    def free(self) -> float:
        return float(self.bank.s[self.b, FREE])

    @property
    def next(self) -> float:
        return float(self.bank.s[self.b, NEXT])

    @property
    def bits(self) -> float:
        return float(self.bank.s[self.b, BITS])

    def send(self, t: float, nbytes: int, fn) -> float:
        """Queue a frame at t; fn(t_arrival) when its last bit is on the wire. -> arrival."""
        B, b = self.bank, self.b
        start = max(t, self.free)
        dt = frame_time(nbytes)
        free = start + dt
        B.s[b, FREE] = free
        B.s[b, BITS] += dt
        h, n = B.i[b]
        if n == CAP:
            raise RuntimeError("a CAN bus's frames in flight overflow CAP")
        k = (h + n) % CAP
        if isinstance(fn, F5Frame):
            B.f[b, k] = free, fn.x, fn.speed * RPM, f5_slew(fn.acc) * B.drives.slew_scale
            B.k[b, k] = F5, fn.i, 0
        else:
            B.n += 1
            B.cbs[B.n] = fn
            B.f[b, k, 0] = free
            B.k[b, k] = CB, -1, B.n
        B.i[b, LEN] += 1
        B.s[b, NEXT] = min(self.next, free)
        return free

    def send_kind(self, t: float, nbytes: int, kind: int, leg: int, k: int, p1: float, p2: float) -> float:
        """Queue a frame of data at t (`send`'s wire, no callback): an ASK (k: the request, p1, p2: its
        epoch, register; a REPLY is the kernel's: balance/fwread.py ready). -> arrival."""
        B, b = self.bank, self.b
        start = max(t, self.free)
        dt = frame_time(nbytes)
        free = start + dt
        B.s[b, FREE] = free
        B.s[b, BITS] += dt
        h, n = B.i[b]
        if n == CAP:
            raise RuntimeError("a CAN bus's frames in flight overflow CAP")
        j = (h + n) % CAP
        B.f[b, j] = free, p1, p2, 0.0
        B.k[b, j] = kind, leg, k
        B.i[b, LEN] += 1
        B.s[b, NEXT] = min(self.next, free)
        return free

    def step(self, t: float) -> None:
        """Deliver every frame whose last bit is in by t."""
        B, b = self.bank, self.b
        while B.i[b, LEN] and B.f[b, h := B.i[b, HEAD], 0] <= t:
            ta = float(B.f[b, h, 0])
            B.i[b] = (h + 1) % CAP, B.i[b, LEN] - 1
            kind, leg, cb = B.k[b, h]
            if kind == F5:  # DriveView.f5 with the numbers it would compute
                B.drives.send(int(leg), ta, 0.0, f5=(float(B.f[b, h, 1]), float(B.f[b, h, 2]), float(B.f[b, h, 3])))
            elif kind == ASK:  # DriveView.request's arrival, as data
                D = B.drives
                K.request(D.F, D.I, D.rxf, D.rxi, int(leg), ta, int(cb), float(B.f[b, h, 1]), float(B.f[b, h, 2]))
            elif kind == REPLY:
                B.on_reply(int(leg), ta, float(B.f[b, h, 1]), int(cb), float(B.f[b, h, 2]), int(B.f[b, h, 3]))
            else:
                B.cbs.pop(int(cb))(ta)
        B.s[b, NEXT] = B.f[b, B.i[b, HEAD], 0] if B.i[b, LEN] else math.inf
