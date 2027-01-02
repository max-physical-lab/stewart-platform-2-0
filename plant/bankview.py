"""The views of plant/bank.py's arrays: drive i of a DriveBank with hwc/motor/emu/drive.py's Drive interface (Plant.drives hands them out).
Drive's command and state logic is Drive's; a view overrides only where the transport differs: its frames and F5s are data
the kernel acts on (DriveBank.send), its flags and counters are the bank's columns."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

import numpy as np

from hwc.motor.emu.drive import Drive
from plant.kernel import (
    ABS0,
    BRAKING,
    BUSY,
    DEAF0,
    DEAF1,
    DELTA,
    DROPPED,
    ENABLED,
    FROZEN,
    HEARD,
    N,
    OMEGA,
    OVER_SINCE,
    PENDING,
    PHASE_OFF,
    REENABLE_AT,
    REFUSED,
    S_R,
    S_RD,
    S_SLEW,
    S_TARGET,
    S_V,
    SERVED,
    SILENCE,
    STALL_ERR,
    STALL_TIME,
    STOPPED,
    TD,
    THETA,
    TRIPPED,
    ZERO_AT,
)
from hwc.motor.emu.servo import RPM, f5_slew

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


class DriveView(Drive):
    """Drive i of a bank: Drive's logic (hwc/motor/emu/drive.py) on the bank's row i."""

    def __init__(self, b: "DriveBank", i: int, clock):
        self.b, self.i, self.clock, self.servo = b, i, clock, _ServoView(b, i)
        self.phase_next: float | None = None  # (Drive's own: only its _enable reads it)

    abs0, zero_at, delta, theta, omega, frozen, heard, served, busy, td = (
        _field(c) for c in (ABS0, ZERO_AT, DELTA, THETA, OMEGA, FROZEN, HEARD, SERVED, BUSY, TD)
    )
    stall_err, stall_time, silence = (_field(c) for c in (STALL_ERR, STALL_TIME, SILENCE))
    enabled, tripped, stopped, braking = (_field(c, bool, "I") for c in (ENABLED, TRIPPED, STOPPED, BRAKING))
    dropped, refused, n = (_field(c, int, "I") for c in (DROPPED, REFUSED, N))
    over_since, reenable_at, phase_off = _opt(OVER_SINCE), _opt(REENABLE_AT), _opt(PHASE_OFF)

    @property
    def deaf(self) -> tuple[float, float]:
        return float(self.b.F[self.i, DEAF0]), float(self.b.F[self.i, DEAF1])

    @deaf.setter
    def deaf(self, w) -> None:
        self.b.F[self.i, DEAF0], self.b.F[self.i, DEAF1] = w

    def step(self, t: float, theta: float, omega: float) -> float:
        """Drive STEP, for a bank of one (a plant steps its bank: DriveBank STEP)."""
        if self.b.n != 1:
            raise ValueError("a bank of several drives steps them together (DriveBank.step)")
        return float(self.b.step(t, [float(theta)], [float(omega)])[0])

    # ---- transport (Drive's hooks, over the bank) ----
    def f5(self, t: float, target: float, speed_rpm: float, acc: int) -> None:
        self.b.send(self.i, t, self.td, f5=(float(target), speed_rpm * RPM, f5_slew(acc) * self.b.slew_scale))

    def _send(self, t: float, delay: float, fn) -> None:
        self.b.send(self.i, t, delay, fn)

    def _at(self, done: float, fn) -> None:
        self.b.push(self.i, done, fn)

    def _drop_f5_before(self, n: int) -> None:
        self.b.drop_f5_before(self.i, n)

    def _servo_idle(self) -> None:
        self.b.I[self.i, PENDING] = 0
