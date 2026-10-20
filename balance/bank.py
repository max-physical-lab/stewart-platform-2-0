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
from .drive import BRAKE, DEAF, REENABLE, REPLY_PROC, RX_DEPTH, SERVICE, WRITE, Drive
from .kernel import (ABS0, BRAKING, BUSY, CB, CLOCKED, DEAD, DEAF0, DEAF1, DELTA, DROPPED, ENABLED, F5, FROZEN,
                     HEARD, N, NEXT_TICK, OMEGA, OVER_SINCE, PENDING, PERIOD, Q_LEN, QCAP, REENABLE_AT, REFUSED,
                     RX_HEAD, RX_LEN, S_R, S_RD, S_SLEW, S_TARGET, S_V, SERVED, SILENCE, STALL_ERR, STALL_LAG,
                     STALL_TIME, STOPPED, TD, THETA, TRIPPED, ZERO_AT)
from .servo import RPM, f5_slew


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


def _field(col: int, kind=float, table: str = "F"):
    def get(self):
        return kind(getattr(self.b, table)[self.i, col])

    def set_(self, v):
        getattr(self.b, table)[self.i, col] = v
    return property(get, set_)


def _opt(col: int):  # a NaN column read as None
    def get(self):
        v = float(self.b.F[self.i, col])
        return None if math.isnan(v) else v

    def set_(self, v):
        self.b.F[self.i, col] = np.nan if v is None else v
    return property(get, set_)


class _ServoView:
    """What Drive.servo shows of the servo (its reference state)."""

    def __init__(self, b: DriveBank, i: int):
        self.b, self.i = b, i

    target, v, slew, r, rd = (_field(c) for c in (S_TARGET, S_V, S_SLEW, S_R, S_RD))


class DriveView:
    """Drive i of a bank, with Drive's interface (balance/drive.py)."""

    def __init__(self, b: DriveBank, i: int, clock):
        self.b, self.i, self.clock, self.servo = b, i, clock, _ServoView(b, i)
        self.td = float(b.F[i, TD])

    abs0, zero_at, delta, theta, omega, frozen, heard, served, busy = (
        _field(c) for c in (ABS0, ZERO_AT, DELTA, THETA, OMEGA, FROZEN, HEARD, SERVED, BUSY))
    stall_err, stall_time, silence = (_field(c) for c in (STALL_ERR, STALL_TIME, SILENCE))
    enabled, tripped, stopped, braking = (_field(c, bool, "I") for c in (ENABLED, TRIPPED, STOPPED, BRAKING))
    dropped, refused, n = (_field(c, int, "I") for c in (DROPPED, REFUSED, N))
    over_since, reenable_at = _opt(OVER_SINCE), _opt(REENABLE_AT)

    @property
    def deaf(self) -> tuple[float, float]:
        return float(self.b.F[self.i, DEAF0]), float(self.b.F[self.i, DEAF1])

    @deaf.setter
    def deaf(self, w) -> None:
        self.b.F[self.i, DEAF0], self.b.F[self.i, DEAF1] = w

    def step(self, t: float, theta: float, omega: float) -> float:
        """Drive.step, for a bank of one (a plant steps its bank: DriveBank.step)."""
        if self.b.n != 1:
            raise ValueError("a bank of several drives steps them together (DriveBank.step)")
        return float(self.b.step(t, [float(theta)], [float(omega)])[0])

    # ---- commands (Drive's) ----
    def request(self, t: float, fn) -> None:
        if self.clock:
            def run(th):
                done = self.served + REPLY_PROC
                self.b.push(self.i, done, lambda th: fn(done))
            self.b.send(self.i, t, 0.0, run)
        else:
            self.heard = max(self.heard, t + SERVICE)
            fn(t)

    def f5(self, t: float, target: float, speed_rpm: float, acc: int) -> None:
        self.b.send(self.i, t, self.td, f5=(float(target), speed_rpm * RPM, f5_slew(acc) * self.b.slew_scale))

    def f3(self, t: float, on: bool) -> None:
        self.b.send(self.i, t, SERVICE, lambda th: self._enable(th) if on else self._disable(th))

    def f7(self, t: float) -> None:
        n = self.n + 1  # this frame's

        def run(th):
            self.b.drop_f5_before(self.i, n)  # an F5 before it never acts after it
            if self.enabled:
                om, sv = self.omega, self.servo
                self.b.I[self.i, PENDING] = 0
                sv.r, sv.rd = th, om
                sv.v, sv.slew = max(abs(om), 1e-3), max(abs(om), 1e-3) / BRAKE
                sv.target = th + om * BRAKE / 2  # constant deceleration to rest in BRAKE
                self.braking = True
        self.b.send(self.i, t, SERVICE, run)

    def zero(self, t: float) -> None:
        def run(th):
            if not self.tripped:
                self.zero_at, self.delta = th, -self.read_err()
        self.b.send(self.i, t, SERVICE, run)

    def clear(self, t: float) -> None:
        def run(th):
            if self.tripped:
                self.tripped, self.over_since = False, None  # 0x3E drops; still disabled
                self.reenable_at = t + REENABLE  # from the send, like the deaf window
                self.deaf = (t + DEAF[0], t + DEAF[1])
        self.b.send(self.i, t, SERVICE, run)

    def set_stall(self, t: float, err: float, time: float, fn=None) -> None:
        def act():
            self.stall_err, self.stall_time = err, time
        self._write(t, act, WRITE, fn)

    def set_silence(self, t: float, silence: float, fn=None) -> None:
        def act():
            self.silence = silence
        self._write(t, act, 0.0, fn)

    def stall_config(self) -> tuple[float, float]:
        return self.stall_err, self.stall_time

    def _write(self, t: float, act, takes: float, fn) -> None:
        fn = fn or (lambda tr: None)
        if not self.clock:
            self.b.send(self.i, t, SERVICE, lambda th: act())
            fn(t)
            return

        def run(th):
            act()
            if not takes:
                fn(self.served)
                return
            done = self.busy = self.served + takes
            self.b.push(self.i, done, lambda th: fn(done))
        self.b.send(self.i, t, 0.0, run)

    def poll(self, t: float) -> None:
        self.heard = max(self.heard, t + SERVICE)

    # ---- state changes ----
    def _hold_here(self, th: float) -> None:
        F, i = self.b.F, self.i
        self.b.I[i, PENDING] = 0
        F[i, S_TARGET] = F[i, S_R] = th
        F[i, S_RD], F[i, S_V], F[i, S_SLEW] = 0.0, math.inf, math.inf
        self.braking = False

    def _at_rest(self) -> bool:
        sv = self.servo
        return abs(sv.r - sv.target) <= K.AT_TARGET and abs(sv.rd) <= K.AT_REST

    def _enable(self, th: float) -> None:
        if self.enabled or self.tripped:
            return
        cleared, self.reenable_at = self.reenable_at is not None, None
        self.delta += self.frozen if cleared else self.read_err()
        self._hold_here(th)
        self.enabled, self.stopped, self.over_since = True, False, None

    def _disable(self, th: float) -> None:
        if not self.enabled:
            return
        if not self._at_rest() or abs(self.read_err()) > K.AT_TARGET:
            self.refused += 1
            return
        self.enabled = False

    # ---- reads ----
    def read_pos(self) -> float:
        return self.theta - self.zero_at

    def read_abs(self) -> float:
        return (self.theta + self.abs0) % (2 * math.pi)

    def read_err(self) -> float:
        return self.frozen if self.tripped else self.theta - self.servo.r
