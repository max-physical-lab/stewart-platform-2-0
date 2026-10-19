"""host/usb.py Link's pipes as arrays (balance/usblink.py: rings of rows, the link's scalars, its
draws), bound to a banked machine: the plant's kernel pumps them between the host's ticks while the
firmware is on (`arm`: host/runner.py), Python the rest (`pump`) with the same functions; the host
reads the reports here (`read`). A report's fields the kernel cannot write (the firmware's state,
its drives', fault, clearable) are Python's, a version per change (`sync`: they change only in
Python, which syncs before every report it sends and every kernel run).
"""

from __future__ import annotations

import math

import numpy as np

from balance import usblink as L

from . import usb
from .machine import Status


def bindable(link, machine) -> bool:
    """A banked SimMachine with its own `send` (a test's spy: the Python pipes), the pipes unused."""
    fw = getattr(machine, "fw", None)
    return (getattr(fw, "banked", False) and "send" not in vars(machine)
            and hasattr(machine, "fields") and link.down.sent == 0 and link.up.sent == 0)


class Rings:
    def __init__(self, link, machine):
        fw, LK, n = machine.fw, link.LK, machine.fw.p.n
        self.link, self.machine, self.fw, self.n = link, machine, fw, n
        self.DR = np.zeros((L.CAP, 2 + n))  # arrival, tag, q
        self.UR = np.zeros((L.CAP, L.UR_T + 2 * n))  # arrival, now, off, version, t, q
        self.RI = np.zeros((2, 2), np.int64)
        LK[L.REPORT_T], LK[L.PERIOD] = link.report_t, link.period
        LK[L.DN_LAST] = LK[L.UP_LAST] = -math.inf
        self.fields: dict = {}  # version -> (state, drives, fault, clearable)
        self.last = None
        self._consts()
        self.arrays = (LK, link.u.U, self.DR, self.UR, self.RI)  # the kernel's (balance/stepper.py)
        link.down = link.up = None  # (theirs now: counts in LK)

    def _consts(self) -> None:
        """The link's numbers as host/usb.py has them now (host/delivery.py quiet_usb sets them)."""
        LK = self.link.LK
        LK[L.LAT0], LK[L.LAT1] = usb.LATENCY
        LK[L.LATE_P], LK[L.LATE_LO], LK[L.LATE_HI] = usb.LATE
        LK[L.DROP] = usb.DROP

    def sync(self) -> None:
        f = self.machine.fields()
        if f != self.last:
            LK = self.link.LK
            LK[L.VER] += 1
            self.fields[int(LK[L.VER])], self.last = f, f

    def arm(self) -> bool:
        """Before a kernel run: whether it pumps the link (the firmware on: G474.usb's frames are
        its playout's), the report's fields synced and a block of draws ahead."""
        on = self.fw.state == "on"
        self.link.LK[L.ON] = on
        if on:
            self.sync()
            self.link.u.top_up()
            self.arrays = (self.link.LK, self.link.u.U, self.DR, self.UR, self.RI)
        return on

    def wake(self) -> float:
        LK, RI = self.link.LK, self.RI
        w = float(LK[L.REPORT_T])
        if RI[L.DN, L.LEN]:
            w = min(w, float(self.DR[RI[L.DN, L.HEAD], 0]))
        return w

    def _room(self, p: int) -> None:
        """A full ring twice as long (its rows from the head, in order)."""
        R = self.DR if p == L.DN else self.UR
        h, m = self.RI[p]
        if m < R.shape[0]:
            return
        G = np.zeros((2 * R.shape[0], R.shape[1]))
        G[:m] = R[(h + np.arange(m)) % R.shape[0]]
        self.RI[p] = 0, m
        if p == L.DN:
            self.DR = G
        else:
            self.UR = G

    def send(self, t: float, q, tag: float) -> None:
        self._consts()
        self.link.u.top_up()
        self._room(L.DN)
        L.put_down(self.link.LK, self.link.u.U, self.DR, self.RI, float(t), float(tag), np.asarray(q, float))

    def pump(self, t: float, machine) -> None:
        """Link.pump in Python (the firmware not on, a frame that starts its playout, …)."""
        LK, DR, RI = self.link.LK, self.DR, self.RI
        while RI[L.DN, L.LEN] and DR[RI[L.DN, L.HEAD], 0] <= t:
            h = RI[L.DN, L.HEAD]
            RI[L.DN] = (h + 1) % DR.shape[0], RI[L.DN, L.LEN] - 1
            machine.send(DR[h, 2:].copy(), float(DR[h, 1]))
        if t >= LK[L.REPORT_T]:
            self.sync()
            self.link.u.top_up()
            self._room(L.UP)
            fw = self.fw
            L.report(LK, self.link.u.U, self.UR, RI, float(t), fw.DF, fw.KF, fw.PL)

    def read(self, t: float):
        UR, RI, got = self.UR, self.RI, None
        while RI[L.UP, L.LEN] and UR[RI[L.UP, L.HEAD], 0] <= t:
            got = RI[L.UP, L.HEAD]
            RI[L.UP] = (got + 1) % UR.shape[0], RI[L.UP, L.LEN] - 1
        if got is not None:
            r, n, v = UR[got], self.n, int(UR[got, 3])
            state, drives, fault, clearable = self.fields[v]
            self.link.status = Status(r[L.UR_T:L.UR_T + n].copy(), r[L.UR_T + n:L.UR_T + 2 * n].copy(), state, drives,
                                      fault, clearable, float(r[1]), float(r[2]))
            for k in [k for k in self.fields if k < v]:
                del self.fields[k]
        return self.link.status

    def counts(self) -> dict:
        """Frames sent, lost, late each way."""
        LK = self.link.LK
        return {w: tuple(int(LK[s + j]) for j in range(3)) for w, s in (("down", L.DN_SENT), ("up", L.UP_SENT))}
