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
- h, the ball's own pull: its centre of mass off its middle by d pulls a rolling ball by g·d_h/(r·(1+k)) (plant/rolling.py `heavy`), so h = g·d/(r·(1+k)) turns exactly with the ball, h' = (z × v/r) × h, and the acceleration gains h_x, h_y. Exact, not a walk: the walk (`heavy_walk`) is only for the spin about the vertical and a slip in a hit, which the model leaves out. Forgotten with the ball's own (a new ball, a hand), kept while it lies (it does not turn, and what a lying ball tells of its pull is told of the place's, less h).
- c, by how much the ball feels a tilt more than one of the host's k.
- the sighting's own error: how far off its middle a ball that is not alike all round is taken to be, by the side it shows. What a frame sees is the
  place and this error together. It stands still with the ball and changes as g does with the way rolled, which costs no acceleration where a real movement
  does: that tells the two apart. Its size is not learnt: any ball may have it, and one that has none is told no worse for it (tests/test_ballfilter.py).

**A ball that lies** says only that friction holds it: the tilt does not move it, so the frames say nothing about g, and a filter that goes on would take
its hold for a pull. It is said to lie once its frames show no speed (control/kfkernel.py `_stands`), and that is the one time it tells of its pull: nothing
pulls it then, to within about its drag. Where its drag alone may have stopped it, it tells of d too, as far as any one place does, and each place once.
From there on x stands still until a frame shows it elsewhere, or all of them together that it creeps.

**How uneven a ball is** differs from ball to ball: a new one is taken for the most uneven there is (`uneven`), and as it rolls for what its places have
pulled by (kfkernel `uneven_found`). Taken for more than it is, a smooth ball has the plate turn against places that are not there; for less, a pit comes as a
surprise.

**A ball in a hand** is held or carried by what the model does not have, and what it does there teaches nothing of the plate or of the ball: d, f and c go back
to what they were before it. The hand shows where a ball goes as no place pulls one (more than HAND_PULL off the level) and where it stops (it stood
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
from control.ballgate import SAME
from core.angle import DEG
from core.units import G_MM

HISTORY = 0.15  # s a frame may be late (> the camera latency)
FRAME_S = 1 / 120  # s between two frames (vision/camd_modes.py "ball")


@dataclass(frozen=True)
class KFSpec:
    meas_mm: float = 0.3  # position noise per axis: pixels + the host's pose belief
    accel: float = 30.0  # mm/s^1.5 (√PSD), unmodeled white acceleration: low, so camera noise does not read as velocity
    uneven: float = 350.0  # mm/s², σ of the pull of one place about the plate's level, of a ball that has not rolled yet and at most (a tennis ball's: 180; docs/balance-limits.md)
    uneven_mm: float = 2.5  # mm, the way over which it changes
    sight_mm: float = 0.2  # mm, σ per axis of the error of a sighting that turns with the ball: a capsule-toy ball's measured 0.21 (hw/ballsample.py)
    sight_way: float = 1.0  # mm, the way over which it changes: that ball's
    heavy_sd: float = 160.0  # mm/s² per axis, prior σ of h, any ball's: √3·160 ≈ 277 of length, the largest pull measured on the real machine (247, a soft baseball; ping-pong 116, tennis ~35)
    heavy_walk: float = 3.0  # mm/s² per √s, what the turn leaves out: spin about the vertical and slip in a hit
    v0: float = 300.0  # mm/s, initial speed uncertainty
    level0: float = 240.0  # mm/s², initial uncertainty of the level and the most it is taken for: REAL's base leans by up to 2.1° (17 runs of 12-25)
    drag0: float = 120.0  # mm/s², the drag of a ball nothing is known of,
    drag_sd: float = 250.0  # and how far off it may be
    gain_sd: float = 0.1  # initial uncertainty of c
    adapt: float = 0.02  # per frame: how fast the noise follows what four successive frames show (≥ meas_mm)
    adapt_scale: float = 1.5  # × the σ the frames show, for the gain: the loop wants more smoothing than the noise


_Numbers = namedtuple(
    "_Numbers", [*[f.name for f in fields(KFSpec)], "radius_mm"]
)  # the spec's numbers, and the radius the sighting was read with (not the spec's: it is the ball's)


def ball_accel(pose, k: float) -> np.ndarray:
    """Plate-frame (x, y) acceleration (mm/s²) of a ball rolling on a plate held at `pose`: pose_rotation(…).T @
    (0, 0, −g) in floats as numpy computes it (a C-ordered R's transpose by dgemv: an fma chain; tests/test_kfkernel.py)."""
    r, p, y = pose[3] * DEG, pose[4] * DEG, pose[5] * DEG
    cr, sr, cp, sp, cy, sy = math.cos(r), math.sin(r), math.cos(p), math.sin(p), math.cos(y), math.sin(y)
    g0 = math.fma(-sp, -G_MM, math.fma(sy * cp, 0.0, cy * cp * 0.0))
    g1 = math.fma(cp * sr, -G_MM, math.fma(sy * sp * sr + cy * cr, 0.0, (cy * sp * sr - sy * cr) * 0.0))
    return np.array([g0 / (1 + k), g1 / (1 + k)])


class BallKF:
    def __init__(self, k: float, spec: KFSpec = KFSpec(), radius_mm: float = 33.5):
        """`radius_mm`: before the first sighting, the radius heavy turns at (the host's configured ball); every sighting told another takes its own (`correct`)."""
        self.k, self.spec = k, spec
        self._radius = self._heavy_radius = float(radius_mm)  # the last sighting's, and the one `heavy` was learnt at
        self._s = _Numbers(*map(float, astuple(spec)), self._radius)
        self.x: np.ndarray | None = None  # control/kfkernel.py's x, now
        self._uneven2 = 0.0  # mm²/s⁴: kfkernel.uneven_found of this ball (`_any_ball`)
        self._hit = -np.inf  # until when x is a ball just hit, as one frame has it (kfkernel `_hit`), not _x taken on
        self.t = 0.0
        self.seen = -np.inf  # exposure time of the last frame with the ball
        self._late = 0.0  # s: the longest that it may have been held back
        self._at = 0.0  # s: the instant of _x and P
        # as the last frame left them, taken on by the inputs that no later one can come before
        self._x, self.P = np.zeros(kfkernel.N), np.zeros((kfkernel.N, kfkernel.N))
        self._m, self._Z = np.zeros(kfkernel.M), np.zeros((kfkernel.FRAMES, 10))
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

    def correct(self, t_meas: float, xy: np.ndarray, blur: float = 0.0, radius: float | None = None) -> None:
        """A frame exposed at t_meas (<= self.t) saw the ball at xy (mm), read with `radius` (mm, the sighting's own, control/ballgate.py BallSize; None: as before);
        `blur` (mm²): this one's noise beyond every frame's. `heavy` turns at the radius it was read with, in the filter and (by `state`) in the law; one told
        another ball's (past BallSize's same-ball band, control/ballgate.py SAME) is forgotten, for what was learnt of it is the other ball's. One older than the
        frame before it, or than HISTORY, is too late to use. A frame whose position is not finite saw nothing: one such number would stay in the state for good
        (every later correction of a NaN is NaN)."""
        if t_meas > self.t + 1e-12:
            raise ValueError(f"frame at {t_meas} s is ahead of the filter ({self.t} s): predict first")
        if not np.isfinite(xy).all() or (self.x is not None and t_meas <= max(self._at, self.seen)):
            return
        z0, z1 = float(xy[0]), float(xy[1])
        inputs = np.array(self._in).reshape(-1, 4)
        changed = self._told_radius(radius)
        if self.x is None:
            self._any_ball()
            kfkernel.begin(self._x, self.P, self._m, self._Z, t_meas, z0, z1, blur, self._level, self._s)
            self.x = self._x.copy()
            kfkernel.on(self.x, inputs, t_meas, self._s)
            self._late, taken = 0.0, t_meas
            self._heavy_radius = self._radius
        else:
            taken = self._seen_stepped(inputs, t_meas, z0, z1, blur, changed)
        self.seen, self._at = t_meas, taken
        while self._in and self._in[0][1] <= taken:
            self._in.popleft()

    def _told_radius(self, radius: float | None) -> bool:
        """The sighting's radius taken in (`correct`): whether it is another ball's, past BallSize's same-ball band."""
        if radius is None:
            return False
        radius = float(radius)
        if not (math.isfinite(radius) and radius > 0):
            raise ValueError(f"a sighting read with radius {radius!r} mm: want a positive number")
        changed = self.x is not None and abs(radius - self._heavy_radius) > SAME * self._heavy_radius
        self._radius, self._s = radius, self._s._replace(radius_mm=radius)
        return changed

    def _seen_stepped(self, inputs, t_meas, z0, z1, blur, changed) -> float:
        """The frame stepped to its taken instant and corrected there, and on to now (`correct`'s else); `changed`: the radius is another ball's, so its heavy is forgotten after."""
        taken, unsure = self._taken(t_meas)
        v, P = self._x[2:4], self.P
        x = self.x
        assert x is not None  # (only called with a ball: correct's else)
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
            blur + float(v @ v + P[2, 2] + P[3, 3]) * unsure,
            x,
            self._s,
        )
        self._hit = self.t + 2 * FRAME_S if hit else -np.inf
        if changed:
            kfkernel.forget_heavy(self._x, self.P, self._Z, self._s)
            x[18:21] = 0.0
            self._heavy_radius = self._radius
            self._any_ball()
        elif not hit and self._m[kfkernel.LIES] == 0:
            self._rolled(math.hypot(self._x[2], self._x[3]) * max(taken - self._at, 0.0))
        return taken

    def _any_ball(self) -> None:
        """Nothing is known of how uneven the ball is."""
        self._uneven2 = (self.spec.uneven / kfkernel.UNEVEN_BY) ** 2
        self._s = self._s._replace(uneven=self.spec.uneven)

    def _rolled(self, way: float) -> None:
        """`way` mm more have shown how uneven it is."""
        self._uneven2 = kfkernel.uneven_found(self._x, self.P, self._uneven2, way, self._s)
        found = max(kfkernel.UNEVEN_BY * math.sqrt(self._uneven2), kfkernel.UNEVEN_MIN)
        self._s = self._s._replace(uneven=min(found, self.spec.uneven))

    def restart(self) -> None:
        """What was followed was not this ball, or is lost: forget it, keep the inputs and the plate's level; the next frame starts anew."""
        if self.x is not None:
            self._level[:] = *self._x[6:8], self.P[6, 6]
        self.x, self._hit = None, -np.inf

    def state(self) -> dict:
        """Now: `ok`, whether there is a ball; `level` (mm/s²; (2,)), the pull of the plate that the host takes for level. With a ball also its position and
        velocity (mm, mm/s), whether it `lies`, the `pull` of the place it is at, its `heavy` (3, mm/s², the ball's own pull, turning with it) at the `radius`
        (mm) the last sighting was read with, its `gain` (by how much the
        ball feels a tilt more than one of the host's k) and its `drag` (mm/s²), whether that is known to be enough
        that it `holds` the ball, `bias` (place's pull, heavy and drag together: what of its acceleration a
        ball rolling so does not owe to the tilt), how fast it rolls out of that place's pull (`fades`, 1/s), `sigma` (1σ of the position) and when it was `seen` last."""
        if (x := self.x) is None:
            return {"ok": False, "level": self._level[:2].copy()}
        return {
            "ok": True,
            "pos": x[:2].copy(),
            "vel": x[2:4].copy(),
            "lies": self.lies,
            "pull": x[4:6].copy(),
            "heavy": x[18:21].copy(),
            "radius": self._radius,
            "gain": float(x[9]),
            "drag": float(x[8]),
            "holds": bool(kfkernel.holds(x, self.P)),
            "bias": x[4:6] + x[18:20] - x[8] * x[2:4] / math.hypot(x[2], x[3], kfkernel.SLOW),
            "level": x[6:8].copy(),
            "fades": 0.0 if self.lies else math.hypot(x[2], x[3]) / self.spec.uneven_mm,
            "sigma": math.sqrt(self.P[0, 0]),
            "seen": self.seen,
        }
