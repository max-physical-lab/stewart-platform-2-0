"""control/kfkernel.py and estimator.ball_accel against the numpy they replaced (`_numpy_step` here, pose_rotation's
transpose times −g): bit for bit where a kernel follows Accelerate's sums (source/float_env.py
mirrors_accelerate), elsewhere within a few ulp of each entry's scale. Steps from the first frame's diagonal P
(zeros: their signs too) and from covariances any run reaches; poses at and about level."""

from typing import Any

import numpy as np
import pytest

from control.estimator import BallKF, KFSpec, ball_accel
from core.units import G_MM
from kin.crank import pose_rotation
from source.float_env import mirrors_accelerate

ULP = 0 if mirrors_accelerate() else 8


def _numpy_step(kf, x, P, a, dt):
    """The step in numpy (the kernel's reference): x F^T + a g^T, F P F^T + Q with BallKF._fq's F, g, Q."""
    F, g, Q = kf._fq(dt)
    return x @ F.T + np.outer(a, g), F @ P @ F.T + Q


def _same(got, ref, scale):
    assert got.dtype == ref.dtype and got.shape == ref.shape
    if ULP == 0:
        assert got.tobytes() == ref.tobytes()
    else:
        assert np.all(np.abs(got - ref) <= ULP * np.finfo(float).eps * scale)


def test_the_step_is_numpys():
    rng, kf = np.random.default_rng(11), BallKF(0.4, KFSpec())
    s = kf.spec
    for n in range(20000):
        dt = rng.choice([1.25e-3, rng.uniform(1e-5, 2e-2)])
        x = rng.normal(size=(2, 3)) * [100, 500, 50]
        if n % 5 == 0:
            P = np.diag([s.meas_mm ** 2, s.v0 ** 2, s.b0 ** 2])
        else:
            L = rng.normal(size=(3, 3)) * rng.uniform(0.1, 300, 3)
            P = L @ L.T
        a = rng.normal(size=2) * 300
        (xg, Pg), (xr, Pr) = kf._step(x, P, a, dt), _numpy_step(kf, x, P, a, dt)
        _same(xg, xr, np.abs(xr).max())
        _same(Pg, Pr, np.abs(Pr).max())


def test_ball_accel_is_numpys():
    rng = np.random.default_rng(12)
    for n in range(20000):
        pose = np.zeros(6) if n % 7 == 0 else np.r_[np.zeros(3), rng.uniform(-15, 15, 3) * (n % 3 != 0)]
        k = 0.4 if n % 2 else 2 / 3
        ref = (pose_rotation(*pose[3:]).T @ np.array([0.0, 0, -G_MM]))[:2] / (1 + k)
        _same(ball_accel(pose, k), ref, G_MM)


class _Ref(BallKF):
    """correct's replay as it was: a copy per entry, the numpy step."""

    def _step(self, x, P, a, dt):
        return _numpy_step(self, x, P, a, dt)

    def correct(self, t_meas, xy):
        from bisect import bisect_right
        from collections import deque
        s, hist = self.spec, list(self.hist)
        i: Any = bisect_right(hist, t_meas, key=lambda h: h[0]) - 1
        i = i if i >= 0 else None
        if i is None and self.x is not None:
            return
        self.seen = max(self.seen, t_meas)
        if s.adapt > 0:
            self._noise(t_meas, xy)
        a = hist[i][3] if i is not None else np.zeros(2)
        if self.x is None or hist[i][1] is None:
            x = np.column_stack([xy, np.zeros(2), np.zeros(2)])
            P = np.diag([s.meas_mm ** 2, s.v0 ** 2, s.b0 ** 2])
        else:
            t0, x, P, _ = hist[i]
            x, P = self._step(x, P, a, t_meas - t0) if t_meas > t0 else (x, P)
            K = P[:, 0] / (P[0, 0] + self._noise_var())
            x = x + np.outer(xy - x[:, 0], K)
            P = P - np.outer(K, P[0, :])
        later = hist[i + 1:] if i is not None else hist
        new = (hist[:i + 1] if i is not None else []) + [(t_meas, x.copy(), P.copy(), a)]
        seq = [(t_meas, a)] + [(h[0], h[3]) for h in later]
        ends = [h[0] for h in later] + [self.t]
        for j, ((tj, aj), t_end) in enumerate(zip(seq, ends, strict=True)):
            if j:
                new.append((tj, x.copy(), P.copy(), aj))
            if t_end > tj:
                x, P = self._step(x, P, aj, t_end - tj)
        self.x, self.P, self.hist = x, P, deque(new)


def _bytes(kf) -> tuple:
    return (kf.r, None if kf.x is None else (kf.x.tobytes(), kf.P.tobytes()), kf.t, kf.seen,
            [(h[0], None if h[1] is None else (h[1].tobytes(), h[2].tobytes()), h[3].tobytes()) for h in kf.hist])


@pytest.mark.parametrize("spec", [KFSpec(adapt=0.0), KFSpec()], ids=["fixed meas_mm", "default (adapt on)"])
def test_correct_replays_as_it_did(spec):
    """A host's run: a tick each 1.25 ms (inputs drawn), frames exposed every 8.3 ms reaching it 20 ms late
    (some a tick apart, one at a tick's instant: a zero-length step), the first before any state."""
    rng = np.random.default_rng(13)
    new, ref = BallKF(0.4, spec), _Ref(0.4, spec)
    t, frames = 0.0, []
    for n in range(2400):
        t += 1.25e-3
        a = rng.normal(size=2) * 300
        for kf in (new, ref):
            kf.predict(t, a)
        if n % 7 == 0:
            frames.append((t - rng.choice([0.0, 3e-4, 1.25e-3]), rng.normal(size=2) * 40))
        while frames and frames[0][0] <= t - 0.02:
            tm, xy = frames.pop(0)
            for kf in (new, ref):
                kf.correct(tm, xy)
        if ULP == 0:
            assert _bytes(new) == _bytes(ref), n
    assert new.x is not None and new.seen > t - 0.05 and len(new.hist) > 100  # frames used, the history full
    if ULP and new.x is not None and ref.x is not None:
        _same(new.x, ref.x, np.abs(ref.x).max())
