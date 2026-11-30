"""The views of plant/bank.py's arrays: drive i of a DriveBank with plant/drive.py's interface (Plant.drives hands them out)."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

import numpy as np

from plant import kernel as K
from plant.drive import BRAKE, DEAF, REENABLE, REPLY_PROC, SERVICE, WRITE
from plant.kernel import (ABS0, BRAKING, BUSY, DEAF0, DEAF1, DELTA, DROPPED, ENABLED, FROZEN, HEARD, N, OMEGA, OVER_SINCE,
                     PENDING, REENABLE_AT, REFUSED, S_R, S_RD, S_SLEW, S_TARGET, S_V, SERVED, SILENCE, STALL_ERR,
                     STALL_TIME, STOPPED, TD, THETA, TRIPPED, ZERO_AT)
from plant.servo import RPM, f5_slew

if TYPE_CHECKING:
    from plant.bank import DriveBank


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

    def __init__(self, b: "DriveBank", i: int):
        self.b, self.i = b, i

    target, v, slew, r, rd = (_field(c) for c in (S_TARGET, S_V, S_SLEW, S_R, S_RD))


class DriveView:
    """Drive i of a bank, with Drive's interface (plant/drive.py)."""

    def __init__(self, b: "DriveBank", i: int, clock):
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
