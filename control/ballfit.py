"""What a rolling ball shows of itself and of the plate, fitted to what the tilt does not explain of its motion:

    missed = level + roll · against + (answer − 1) · tilt

missed  (2,) mm/s²: the ball's acceleration less the one the tilt implies (the bias of control/estimator.py)
against the unit vector against the ball's motion
tilt    (2,) mm/s²: the acceleration the tilt implies for the ball the host believes in

level   (2,) mm/s²: what the plate does to a ball by itself, its base being off level: it does not turn with the ball
roll    mm/s²: the ball's resistance to rolling (a tennis ball's is 113 on REAL)
answer  how strongly the ball answers the tilt: 1 as the model says, less for a ball whose mass sits farther out or that slips as it rolls (REAL: 0.7)

Least squares over the last MEMORY_S of rolling, each number with its standard deviation: a number not known yet is the one the model has (roll 0, answer 1) with
the spread of all balls (ROLL_SD, ANSWER_SD), and `level` 0 with inf. What the ball's motion cannot tell apart stays so: one that has rolled only one way
shows a level or a resistance, and all of it counts as level. The deviations come from what the fit leaves unexplained, so a ball that does not do as the model
says (a hand at it) makes both numbers uncertain, and an uncertain number stays near the model's.

Only a ball that rolls for certain is learnt from (`add`'s callers say when): one that lies, or is held, leaves the whole tilt unexplained."""

from __future__ import annotations

import math
from typing import Any, NamedTuple

import numpy as np

MEMORY_S = 8.0  # s of rolling that count
ROLL_SD, ANSWER_SD = 200.0, 0.2  # of all balls about the model's (hw/ballsample.py: roll 16–385 mm/s², answer 0.73–1.11)
MISSED_SD = 60.0  # mm/s² that a first second of rolling is taken to leave unexplained
MISSED_S = 0.2  # s: readings of `missed` nearer than this are one (the filter's own time)
ODD, ODD_S = 3.5, 0.5  # deviations: a reading farther from the fit than this is not the ball's own; s of them, and it is another ball


class Fit(NamedTuple):
    level: np.ndarray
    level_sd: float
    roll: float
    roll_sd: float
    answer: float
    answer_sd: float

    def told(self) -> dict[str, Any]:
        """As json (host/schema/page.schema.json): `level_sd` None while nothing is known."""
        level = [round(float(v), 1) for v in self.level]
        sd = round(self.level_sd, 1) if math.isfinite(self.level_sd) else None
        roll, answer = (round(self.roll, 1), round(self.roll_sd, 1)), (round(self.answer, 3), round(self.answer_sd, 3))
        return dict(zip(self._fields, (level, sd, *roll, *answer), strict=True))


UNKNOWN = Fit(np.zeros(2), math.inf, 0.0, ROLL_SD, 1.0, ANSWER_SD)


def _dot(p: complex, q: complex) -> float:
    return p.real * q.real + p.imag * q.imag


class BallFit:
    def __init__(self, roll_max: float, answer_max: float):
        """The most that is learnt: `roll` in [0, roll_max], `answer` within `answer_max` of 1 (0: not learnt)."""
        self.roll_max, self.answer_max = roll_max, answer_max
        self.forget()

    def forget(self) -> None:
        """Another ball."""
        self.now = UNKNOWN
        self._n = 0.0  # s, and over them the integrals of missed, against, tilt (vectors as complex numbers) and of their products
        self._m = self._u = self._a = 0j
        self._mm = self._mu = self._ma = self._ua = self._aa = 0.0
        self._noise = MISSED_SD**2 * MISSED_S  # (mm/s²)² s
        self._odd = 0.0  # s

    def add(self, dt: float, against, tilt, missed) -> None:
        """`dt` s more of a ball that rolls. What is far from what the fit expects (a hand takes the ball, a push) is left out, and when that goes on for ODD_S
        the ball is another: the fit starts again."""
        u, a, m, k = complex(*against), complex(*tilt), complex(*missed), math.exp(-dt / MEMORY_S)
        f = self.now
        odd = abs(m - complex(*f.level) - f.roll * u - (f.answer - 1) * a)
        if odd**2 > ODD**2 * (max(self._noise / MISSED_S, MISSED_SD**2) + f.level_sd**2 + f.roll_sd**2 + (f.answer_sd * abs(a)) ** 2):
            self._odd += dt
            if self._odd < ODD_S:
                return
            self.forget()
        self._odd = max(self._odd - dt, 0.0)
        self._n = n = self._n * k + dt
        self._m, self._u, self._a = self._m * k + m * dt, self._u * k + u * dt, self._a * k + a * dt
        self._mm, self._mu, self._ma = (
            s * k + _dot(p, q) * dt for s, p, q in ((self._mm, m, m), (self._mu, m, u), (self._ma, m, a))
        )
        self._ua, self._aa = self._ua * k + _dot(u, a) * dt, self._aa * k + _dot(a, a) * dt
        # about their means (the level taken out)
        mm, mu, ma = (s - _dot(self._m, p) / n for s, p in ((self._mm, self._m), (self._mu, self._u), (self._ma, self._a)))
        ua, uu, aa = self._ua - _dot(self._u, self._a) / n, n - abs(self._u) ** 2 / n, self._aa - abs(self._a) ** 2 / n
        U, A = uu + self._noise / ROLL_SD**2, aa + self._noise / ANSWER_SD**2
        det = U * A - ua * ua
        # (each within its bound, the other the best with it)
        roll = min(max((mu * A - ma * ua) / det, 0.0), self.roll_max)
        gain = min(max((ma - roll * ua) / A, -self.answer_max), self.answer_max)
        roll = min(max((mu - gain * ua) / U, 0.0), self.roll_max)
        left = max(mm - 2 * (roll * mu + gain * ma - roll * gain * ua) + roll * roll * uu + gain * gain * aa, 0.0)
        self._noise = MISSED_S * (2 * MISSED_SD**2 + left) / (2 * (1 + n))
        level = (self._m - roll * self._u - gain * self._a) / n
        vr, va, both = self._noise * A / det, self._noise * U / det, -self._noise * ua / det
        spread = abs(self._u) ** 2 * vr + abs(self._a) ** 2 * va + 2 * _dot(self._u, self._a) * both
        self.now = Fit(
            np.array([level.real, level.imag]),
            math.sqrt(self._noise / n + spread / n**2),
            roll,
            math.sqrt(vr),
            1 + gain,
            math.sqrt(va),
        )
