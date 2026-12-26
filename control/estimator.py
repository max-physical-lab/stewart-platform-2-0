"""The ball's state now, from frames that arrive late: a Kalman filter that knows a ball that rolls from one that lies.

**A ball that rolls**, in the plate's frame (mm, s), both axes in one covariance:

    ṗ = v        v̇ = (1 + c)·a + g − f·v/√(|v|² + SLOW²)

a is what the host's own command implies, a = g_plate,tangential(command)/(1 + k) (a ball rolling without slip; the plate's own motion is neglected: the
balancer turns the plate about the point where its rotation leaves the ball alone, control/balancer.py). The rest is estimated, of any ball:

- g, the pull of the place it is at: the level of the plate, and the ball itself, which is not round (a tennis ball's felt pulls it up to 350 mm/s² one way
  here and another way 5 mm on; hw/ball.py `relief`). So it changes with the way rolled and not with time, as a Matérn-3/2 process of `uneven` mm/s² over
  `uneven_mm` about the level d; J is its slope along the plate. A filter that lets one bias drift with time instead has to choose between lagging behind it
  in motion and reading noise at rest: one of 500 mm/s² per √s is off by as much as the whole pull while a tennis ball moves (tests/test_ballfilter.py).
- f, the drag of its rolling, which turns with the way it goes: kept apart from g, since it turns at once when the ball does.
- c, by how much the ball feels a tilt more than one of the host's k.
- h, the pull of its heavy side (its centre of mass off its middle): three numbers in the plate frame (the plane part in
  the pull, the normal part held for when it rolls down into the plane) that turn with the way rolled, w = z×v/r, r in mm
  as the trial reads the ball with. Constant in the ball's own frame, so it is told apart from the place's pull, which
  changes every few mm rolled, by that alone. The turn is only as good as r (and slip and spin): after an angle rolled it
  keeps exp(-angle/HEAVY_RAD) of itself (control/kfkernel.py), its prior given back in its covariance and the pull's.

**A ball that lies** says only that friction holds it: the tilt does not move it, so the frames say nothing about g, and a filter that goes on would take
its hold for a pull. It is said to lie once its frames show no speed (control/kfkernel.py `_stands`), and that is the one time it tells of its pull: nothing
pulls it then, to within about its drag. Where its drag alone may have stopped it, it tells of d too, as far as any one place does, and each place once.
From there on x stands still until a frame shows it elsewhere, or all of them together that it creeps.

**A ball in a hand** is held or carried by what the model does not have, and what it does there teaches nothing of the plate or of the ball: d, f and c go back
to what they were before it. The hand shows where a ball goes as no place pulls one (more than PULL_SD of `uneven` off the level) and where it stops (it stood
for a while before it is said to lie). After the first they are no surer than those of a ball just found: a hand that brought it may have taught them before.

**Frames that do not show the ball** (a glint, a hand, the camera's own hops) are told by how far they are off where the ball should be, against what frames
miss by as a rule, and passed over; a third such frame in a row is believed (control/kfkernel.py `_odd`). What noise the frames have is the median of what
they show, so that a few odd ones among them do not raise it. One that a ball just hit would show is acted on until the next, or for
two frames' time, and not remembered (`_hit`).

**A frame's time** may be wrong too: a camera that holds frames back gives several at once, said to be of when they came. The first one after a gap may be as
old as the gap, but for the time between two frames, and one that comes sooner after another than frames are taken was held back with it. Such a frame is
taken for one of the middle of that time, and says less by as much as the ball may go in half of it. (Taken at its word, an old one stops the ball, and the
right ones after it are odd.)

Frames come `latency` s after their exposure. The filter keeps the state of its last frame and the inputs since; a frame takes that state to its exposure,
corrects it there, and goes on by the inputs to now. So the estimate the controller reads is for this instant, not for the frame's.
"""

from __future__ import annotations

import math
from collections import deque, namedtuple
from dataclasses import astuple, dataclass, fields

import numpy as np

from control import kfkernel
from control.ballgate import GAP_S, SAME
from core.angle import DEG
from core.units import G_MM

HISTORY = 0.15  # s a frame may be late (> the camera latency)
FRAME_S = 1 / 120  # s between two frames (vision/camd_modes.py "ball")


@dataclass(frozen=True)
class KFSpec:
    meas_mm: float = 0.3  # position noise per axis: pixels + the host's pose belief
    accel: float = 30.0  # mm/s^1.5 (√PSD), unmodeled white acceleration: low, so camera noise does not read as velocity
    uneven: float = 350.0  # mm/s², σ of the pull of one place about the plate's level (a tennis ball's: 180; docs/balance-limits.md)
    uneven_mm: float = 2.5  # mm, the way over which it changes
    v0: float = 300.0  # mm/s, initial speed uncertainty
    level0: float = 240.0  # mm/s², initial uncertainty of the level and the most it is taken for: REAL's base leans by up to 2.1° (17 runs of 12-25)
    drag0: float = 120.0  # mm/s², the drag of a ball nothing is known of,
    drag_sd: float = 250.0  # and how far off it may be
    gain_sd: float = 0.1  # initial uncertainty of c
    adapt: float = 0.02  # per frame: how fast the noise follows what four successive frames show (≥ meas_mm)
    adapt_scale: float = 1.5  # × the σ the frames show, for the gain: the loop wants more smoothing than the noise
    # hw/ballsample.py draws offsets uniformly from 0 to 0.6 mm. An unknown orientation can put the full RMS offset on one axis.
    heavy_mm: float = 0.6 / math.sqrt(3)

    def heavy(self, k: float, radius_mm: float) -> float:
        """Prior per-axis pull SD (mm/s²) of the offset centre of mass, for I = k m r²."""
        return G_MM * self.heavy_mm / ((1 + k) * radius_mm)


_Numbers = namedtuple(
    "_Numbers", [f.name for f in fields(KFSpec)] + ["radius_mm", "heavy"]
)  # (what a kernel can be given)


def ball_accel(pose, k: float) -> np.ndarray:
    """Plate-frame (x, y) acceleration (mm/s²) of a ball rolling on a plate held at `pose`: pose_rotation(…).T @
    (0, 0, −g) in floats as numpy computes it (a C-ordered R's transpose by dgemv: an fma chain; tests/test_kfkernel.py)."""
    r, p, y = pose[3] * DEG, pose[4] * DEG, pose[5] * DEG
    cr, sr, cp, sp, cy, sy = math.cos(r), math.sin(r), math.cos(p), math.sin(p), math.cos(y), math.sin(y)
    g0 = math.fma(-sp, -G_MM, math.fma(sy * cp, 0.0, cy * cp * 0.0))
    g1 = math.fma(cp * sr, -G_MM, math.fma(sy * sp * sr + cy * cr, 0.0, (cy * sp * sr - sy * cr) * 0.0))
    return np.array([g0 / (1 + k), g1 / (1 + k)])


def _radius(mm: float) -> float:
    if not math.isfinite(mm) or mm <= 0:
        raise ValueError(f"ball radius {mm} mm: supply a finite positive radius")
    return float(mm)


class BallKF:
    def __init__(self, k: float, spec: KFSpec = KFSpec(), *, radius_mm: float):
        self.k, self.spec = k, spec
        self.x: np.ndarray | None = None  # control/kfkernel.py's x, now
        radius_mm = _radius(radius_mm)
        self._s = _Numbers(*map(float, astuple(spec)), radius_mm, spec.heavy(k, radius_mm))
        self._hit = -np.inf  # until when x is a ball just hit, as one frame has it (kfkernel `_hit`), not _x taken on
        self.t = 0.0
        self.seen = -np.inf  # exposure time of the last frame with the ball
        self._late = 0.0  # s: the longest that it may have been held back
        self._at = 0.0  # s: the instant of _x and P
        # as the last frame left them, taken on by the inputs that no later one can come before
        self._x, self.P = np.zeros(kfkernel.N), np.zeros((kfkernel.N, kfkernel.N))
        self._m, self._Z = np.zeros(kfkernel.M), np.zeros((kfkernel.FRAMES, 7))
        self._m[kfkernel.NOISE] = (spec.meas_mm / spec.adapt_scale) ** 2  # (the gain starts at meas_mm's)
        self._in: deque[tuple[float, float, float, float]] = deque()  # (from, to, input) of each step since then
        self._level = np.array([0.0, 0.0, spec.level0**2])  # mm/s², and its variance: the plate's, of any ball

    @property
    def lies(self) -> bool:
        return self.x is not None and self.t >= self._hit and bool(self._m[kfkernel.LIES] > 0)

    @property
    def noise(self) -> float:
        """mm², the variance that the last frames show of their own."""
        return float(self._m[kfkernel.NOISE])

    def predict(self, t: float, a: np.ndarray) -> None:
        """Advance to t with the input acceleration `a` (2,) held since self.t.
        Before the first frame only the inputs are kept (x is None)."""
        if t < self.t - 1e-12:
            raise ValueError(f"predict to {t} s: the filter is already at {self.t} s")
        if t > self.t:
            a0, a1 = float(a[0]), float(a[1])
            self._in.append((self.t, t, a0, a1))
            if self.x is not None and not self.lies:
                kfkernel.ahead(self.x, a0, a1, t - self.t, self._s)
            while self._in[0][1] < t - HISTORY:
                self._pass(*self._in.popleft())
        if self.x is not None and self.t < self._hit <= t:  # (no second frame of it came)
            self.x[:] = self._x
            if self._m[kfkernel.LIES] == 0:
                kfkernel.on(self.x, np.array(self._in).reshape(-1, 4), self._at, self._s)
        self.t = t

    def _pass(self, start: float, end: float, a0: float, a1: float) -> None:
        """No frame of this step will come any more: the state it would have corrected goes over it."""
        if self.x is not None and end > self._at:
            if self._m[kfkernel.LIES] == 0:
                kfkernel.step(self._x, self.P, a0, a1, end - max(start, self._at), self._s)
            self._at = end

    def _taken(self, t: float) -> tuple[float, float]:
        """When a frame said to be of t was taken (s; the module docstring), and the variance of that (s²)."""
        gap = t - self.seen
        self._late = max((gap if gap > FRAME_S / 2 else self._late + gap) - FRAME_S, 0.0)
        return t - self._late / 2, self._late**2 / 12

    def correct(self, t_meas: float, xy: np.ndarray, blur: float = 0.0, *, radius_mm: float | None = None) -> None:
        """A frame exposed at t_meas (<= self.t) saw the ball at xy (mm); `blur` (mm²): this one's noise beyond every frame's.
        An accepted radius applies from this frame on. One older than the frame before it, or
        than HISTORY, is too late to use. A frame whose position is not finite saw nothing: one such number would stay in the state for good (every later
        correction of a NaN is NaN)."""
        if t_meas > self.t + 1e-12:
            raise ValueError(f"frame at {t_meas} s is ahead of the filter ({self.t} s): predict first")
        if not np.isfinite(xy).all() or (self.x is not None and t_meas <= max(self._at, self.seen)):
            return
        previous = self._s
        if radius_mm is not None and radius_mm != previous.radius_mm:
            radius_mm = _radius(radius_mm)
            self._s = previous._replace(radius_mm=radius_mm, heavy=self.spec.heavy(self.k, radius_mm))
            if abs(radius_mm - previous.radius_mm) > SAME * previous.radius_mm:
                self.restart()
        z0, z1 = float(xy[0]), float(xy[1])
        inputs = np.array(self._in).reshape(-1, 4)
        if self.x is None:
            kfkernel.begin(self._x, self.P, self._m, self._Z, t_meas, z0, z1, blur, self._level, self._s)
            self.x = self._x.copy()
            kfkernel.on(self.x, inputs, t_meas, self._s)
            self._late, taken = 0.0, t_meas
        else:
            taken, unsure = self._taken(t_meas)
            v, P = self._x[2:4], self.P
            blur += float(v @ v + P[2, 2] + P[3, 3]) * unsure
            hit = kfkernel.seen(
                self._x,
                self.P,
                self._m,
                self._Z,
                inputs,
                self._at,
                taken,
                t_meas,
                z0,
                z1,
                blur,
                self.x,
                previous,
                self._s,
                t_meas - self.seen > GAP_S,
            )
            self._hit = self.t + 2 * FRAME_S if hit else -np.inf
        self.seen, self._at = t_meas, taken
        while self._in and self._in[0][1] <= taken:
            self._in.popleft()

    def restart(self) -> None:
        """What was followed was not this ball, or is lost: forget it, keep the inputs and the plate's level; the next frame starts anew."""
        if self.x is not None:
            self._level[:] = *self._x[6:8], self.P[6, 6]
        self.x, self._hit = None, -np.inf

    def state(self) -> dict:
        """Now: `ok`, whether there is a ball; `level` (mm/s²; (2,)), the pull of the plate that the host takes for level. With a ball also its position and
        velocity (mm, mm/s), whether it `lies`, the `pull` it is under at its place (the place's pull, its heavy side's plane part in it),
        its `heavy` side's pull (mm/s², plate frame: plane and normal), the traces of the planar velocity, side and cross covariance
        blocks (`vel_var`, `heavy_var`, `vel_heavy_cov` at the last correction),
        the `radius` (mm) it is turned with, its `gain` (by how much the
        ball feels a tilt more than one of the host's k) and its `drag` (mm/s²), whether that is known to be enough
        that it `holds` the ball or known to be too little (`free`), `bias` (both together: what of its acceleration a
        ball rolling so does not owe to the tilt), how fast it rolls out of that place's pull (`fades`, 1/s), `sigma` (1σ of the position) and when it was `seen` last."""
        if (x := self.x) is None:
            return {"ok": False, "level": self._level[:2].copy()}
        return {
            "ok": True,
            "pos": x[:2].copy(),
            "vel": x[2:4].copy(),
            "lies": self.lies,
            "pull": x[4:6].copy(),
            "heavy": x[13:16].copy(),
            "vel_var": float(self.P[2, 2] + self.P[3, 3]),
            "vel_heavy_cov": float(self.P[2, 13] + self.P[3, 14]),
            "heavy_var": float(self.P[13, 13] + self.P[14, 14]),
            "radius": float(self._s.radius_mm),
            "gain": float(x[9]),
            "drag": float(x[8]),
            "holds": bool(kfkernel.holds(x, self.P)),
            "free": bool(x[8] + math.sqrt(self.P[8, 8]) < kfkernel.FAINT),
            "bias": x[4:6] - x[8] * x[2:4] / math.hypot(x[2], x[3], kfkernel.SLOW),
            "level": x[6:8].copy(),
            "fades": 0.0 if self.lies else math.hypot(x[2], x[3]) / self.spec.uneven_mm,
            "sigma": math.sqrt(self.P[0, 0]),
            "seen": self.seen,
        }
