"""A plant's drives as arrays: balance/drive.py's model, stepped by numba
(balance/kernel.py). Pure performance: the same frames, the same state
changes in the same order, the same bits (tests/test_bank.py: step by step
against the Python Drive, the reference). An F5 and a read (balance/fwread.py)
are data the kernel acts on; every other frame (rare: power, zero, clear,
settings) a Python closure here, as in Drive, run when the kernel reaches it.

`DriveBank(p, td, abs0, clocks)` holds n drives; `bank[i]` (`views`) is drive i with
Drive's interface (what Plant.drives hands out). `step(t, theta, omega)` steps them
all: α_cmd each (0: no torque), as [Drive.step(...) for each].
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from . import fwread
from . import kernel as K
from .bankview import DriveView
from .drive import RX_DEPTH, Drive
from .kernel import (ABS0, BUSY, CB, CLOCKED, DEAD, DEAF0, DEAF1, DROPPED, F5, HEARD, N, NEXT_TICK, OMEGA,
                     OVER_SINCE, PERIOD, Q_LEN, QCAP, REENABLE_AT, RX_HEAD, RX_LEN, S_SLEW, S_V, STALL_LAG, TD, THETA)


class DriveBank:
    def __init__(self, p: dict, td=None, abs0=None, clocks=None, n: int = 6):
        self.p, self.n = p, n
        td = [None] * n if td is None else td
        abs0 = np.zeros(n) if abs0 is None else abs0
        clocks = [None] * n if clocks is None else clocks
        F, I = self.F, self.I = np.zeros((n, K.NF)), np.zeros((n, K.NI), np.int64)
        F[:, TD] = [p["td"] if x is None else x for x in td]
        F[:, ABS0] = abs0
        F[:, [OVER_SINCE, REENABLE_AT]] = np.nan
        F[:, DEAF0], F[:, DEAF1], F[:, BUSY] = math.inf, -math.inf, -math.inf
        F[:, S_V] = F[:, S_SLEW] = math.inf  # Servo(p, 0, 0): target, r, rd 0
        for i, c in enumerate(clocks):  # the delays a Drive derives, from a Drive (balance/drive.py owns them)
            ref = Drive(p, td[i], float(abs0[i]), c)
            F[i, STALL_LAG] = getattr(ref, "stall_lag", 0.0)  # 0x9D's lag past its window, where modeled
            if c:
                I[i, CLOCKED] = 1
                F[i, PERIOD], F[i, NEXT_TICK], F[i, DEAD] = c[0], c[1], ref.dead
        self.rxf, self.rxi = np.zeros((n, RX_DEPTH, 4)), np.zeros((n, RX_DEPTH, 3), np.int64)
        self.qf, self.qi = np.zeros((n, QCAP, 4)), np.zeros((n, QCAP, 3), np.int64)
        self.P = K.pack(p)
        self.slew_scale = p["acc"]
        self.cbs: dict = {}  # id -> fn(θ): the frames the kernel hands back
        self.wires: Any = None  # the CAN buses' wires (balance/canbank.py sets it): REPLY_DUE reads them
        self.k = 0
        self.alpha, self.out = np.zeros(n), np.zeros(2, np.int64)
        self.views = [DriveView(self, i, clocks[i]) for i in range(n)]

    def __getitem__(self, i: int) -> "DriveView":
        return self.views[i]

    def __len__(self) -> int:
        return self.n

    def step(self, t: float, theta, omega) -> np.ndarray:
        """Every drive at t on its shaft (θ, ω) -> α_cmd (a view: the next step overwrites it)."""
        self.F[:, THETA], self.F[:, OMEGA] = theta, omega
        self.run(float(t), 0)
        return self.alpha

    def run(self, t: float, i: int) -> None:
        """The kernel from drive i on, each callback run as its turn comes."""
        F, I, out = self.F, self.I, self.out
        while (i := K.drives(F, I, self.rxf, self.rxi, self.qf, self.qi, self.P, t, i, self.alpha, out)) < self.n:
            self.callback(i, int(out[1]))

    def callback(self, i: int, cb: int) -> None:
        """The kernel stopped at drive i for: a closure (cb ≥ 0), ROOM (grown, as push), REPLY_DUE (fwread.ready)."""
        if cb == K.ROOM:
            self._room(i)
        elif cb == K.REPLY_DUE:
            w = self.wires
            fwread.ready(self.F, self.I, self.qf, self.qi, i, int(w.bus_of[i]), w.f, w.k, w.i, w.s)
        else:
            self.cbs.pop(cb)(float(self.F[i, THETA]))

    # ---- frames in (Drive._send) ----
    def send(self, i: int, t: float, delay: float, fn=None, f5=None) -> None:
        """A frame for drive i at t: an F5 (f5 = (target, rad/s, slew)) or fn(θ)."""
        F, I = self.F, self.I
        if I[i, CLOCKED] and I[i, RX_LEN] >= RX_DEPTH:  # full: the newest is lost, unseen
            I[i, DROPPED] += 1
            return
        I[i, N] += 1
        n, kind = int(I[i, N]), CB if f5 is None else F5
        cb = 0
        if fn is not None:
            self.k += 1
            cb, self.cbs[self.k] = self.k, fn
        pay = f5 or (0.0, 0.0, 0.0)
        if I[i, CLOCKED]:
            k = (I[i, RX_HEAD] + I[i, RX_LEN]) % RX_DEPTH
            self.rxf[i, k], self.rxi[i, k] = (t, *pay), (n, kind, cb)
            I[i, RX_LEN] += 1
            F[i, HEARD] = max(float(F[i, HEARD]), t)
            return
        self._room(i)
        K.qpush(I, self.qf, self.qi, i, t + delay, n, kind, cb, *pay)
        F[i, HEARD] = max(float(F[i, HEARD]), t + delay)

    def push(self, i: int, t: float, fn) -> None:
        """A callback into drive i's in-flight list at t (a reply: Drive._write)."""
        self.I[i, N] += 1
        self.k += 1
        self.cbs[self.k] = fn
        self._room(i)
        K.qpush(self.I, self.qf, self.qi, i, t, int(self.I[i, N]), CB, self.k, 0.0, 0.0, 0.0)

    def _room(self, i: int) -> None:
        """Drive i's in-flight list one longer if it is full (Drive's heap has no bound)."""
        if self.I[i, Q_LEN] == self.qf.shape[1]:
            self.qf = np.concatenate([self.qf, np.zeros_like(self.qf)], axis=1)
            self.qi = np.concatenate([self.qi, np.zeros_like(self.qi)], axis=1)

    def drop_f5_before(self, i: int, n: int) -> None:
        """F7: an F5 sent before frame n never acts after it."""
        qi, m = self.qi, int(self.I[i, Q_LEN])
        keep = [k for k in range(m) if not (qi[i, k, 1] == F5 and qi[i, k, 0] < n)]
        for a in (self.qf, qi):
            a[i, :len(keep)] = a[i, keep]
        self.I[i, Q_LEN] = len(keep)
