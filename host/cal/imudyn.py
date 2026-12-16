"""The plate's IMU against the encoders in motion: what each sees, aligned in time, the IMU's mount, lever arm and errors identified.

First principles. The encoders read the cranks; the plate's attitude follows from them through the kinematics (FK) only as far as the
legs are rigid, their backlash rests where it is assumed and the geometry is the calibrated one. A gyro reads the plate's own angular
rate, an accelerometer its specific force (gravity and acceleration): what the plate does, whatever the legs did. So, compared:
- the gyro gives the plate's rate directly, at up to 1 kHz (the encoders' FK: each leg's reads at ~100 Hz, differenced twice for an
  acceleration); where they disagree in motion is the legs' compliance, backlash and the FK's model error, seen frequency by frequency
  (`response`), and the IMU's latency against the encoders' clock (`tau`);
- the accelerometer at rest gives the plate's tilt against gravity, absolutely: the one reference neither the encoders nor the camera
  have (their frame is the base's, whose own tilt is `level`), and per still the FK's attitude error against it (`statics`);
- neither sees yaw against gravity or any position: those stay the encoders' and the camera's.

The model (body = the plate's frame; A = the sensor's axes in it, columns; k a per-axis sensitivity, b a bias; τ the IMU's lag on its
mapped time):
    gyro   w(t) = k_g ⊙ (A_gᵀ ω(t − τ)) + b_g
    accel  f(t) = k_a ⊙ (A_aᵀ [Rᵀ (ä/g0 + v) + (α × r + ω × (ω × r))/g0]) (t − τ) + b_a,   v = rotvec([lx, ly, 0]) e_z
with ω, α the plate's rate and its derivative (body), ä the plate origin's acceleration (base), R its attitude, r the IMU's place on
the plate (mm) and v the true vertical in the base's frame. The gyro fixes A_g only about the axes the motion turns: a
record that turns about one axis (12-05 c1205h, c1205i: rates 25 : 1.4 : 0.9 °/s rms) leaves the turn about that axis and the other
axes' k free, and a free fit took them to 0.19 and 2.09 and the mount 34-42° off the CAD's. So the fit starts from what is known: the
CAD's frame within ROT_TOL and the datasheet's k within KG_TOL, each a prior term (MAP), the data weighed by its own residual; what the
motion does not excite stays at the prior, and its posterior sd says so (`GyroFit.sd`, against the tolerance). The gains are fitted
only when every turn is pinned to a quarter of its prior (GAIN_TURN_SD); otherwise they stay at the datasheet's centre
(`GyroFit.gains_held`): a gain on an axis the record turns trades with the encoders' own gain error, and a one-axis record cannot
separate the two (12-05 h: gains 0.91 and 0.79 against 0.99 and 1.00 from the every-leg record g; synthetic, a 25 % encoder error on
the roll: the free mount 5.8° off, the held one 2.0°, clean 1.9°). A_a = A_g (one die).

The encoders' side is differentiated: it is smoothed (a Savitzky-Golay window `win`), and the IMU's side by the same window so that
both carry the same low-pass. Times: the IMU's stamps are the ESP's clock (unwrapped: `unwrap`), mapped to the host's by the least
arrival delay over the record (`lower_line`, NTP's minimum filter as a line: drift included); what that map leaves (the least delay
itself, the sensor's filter) is τ, fitted.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation

from core.peak import parabola_vertex

G0 = 9.80665
EZ = np.array([0.0, 0.0, 1.0])
WIN = 0.04  # s: the smoothing window both sides carry (a 2nd-order fit over it passes ~10 Hz flat: past the plate's motion, under the reads' 50 Hz)
HOLD_RATE = np.radians(0.3)  # rad/s: the plate is still below this (the encoders' rate, smoothed)
HOLD_MIN = 1.0  # s: a still at least this long


def unwrap(stamp: np.ndarray, arrive: np.ndarray, wrap: float = 100.0) -> np.ndarray:
    """The ESP's stamps (s mod `wrap`, in their arrival order) made monotonic: the wraps between two samples are the ones their arrivals'
    step says (a step back alone misses the whole wraps of a gap: the 2026-12-04 campaign's link loss left one of 23 s and more)."""
    s = np.asarray(stamp, float)
    k = np.rint((np.diff(np.asarray(arrive, float)) - np.diff(s)) / wrap)
    return s + wrap * np.concatenate([[0], np.cumsum(k)])


def lower_line(x: np.ndarray, y: np.ndarray) -> tuple[float, float]:
    """(intercept, slope) of the line under every (x, y) that touches their lower hull where the mean x is: the one minimising
    Σ (y − line) under them all (a linear program whose optimum is that hull edge). x the device's time, y arrival − device time: the
    least delay, its drift as the slope."""
    order = np.argsort(x, kind="stable")
    hx, hy = np.asarray(x, float)[order], np.asarray(y, float)[order]
    hull: list[int] = []
    for i in range(len(hx)):
        while len(hull) >= 2:
            a, b = hull[-2], hull[-1]
            if (hx[b] - hx[a]) * (hy[i] - hy[a]) - (hy[b] - hy[a]) * (hx[i] - hx[a]) <= 0:
                hull.pop()
            else:
                break
        hull.append(i)
    if len(hull) == 1:
        return float(hy[hull[0]]), 0.0
    xm = float(np.mean(x))
    j = int(np.clip(np.searchsorted(hx[hull], xm) - 1, 0, len(hull) - 2))
    a, b = hull[j], hull[j + 1]
    slope = (hy[b] - hy[a]) / (hx[b] - hx[a]) if hx[b] > hx[a] else 0.0
    return float(hy[a] - slope * hx[a]), float(slope)


def host_times(stamp: np.ndarray, arrive: np.ndarray, wrap: float = 100.0) -> np.ndarray:
    """The host time of each IMU sample: its ESP stamp (mod `wrap`) unwrapped and mapped by the least arrival delay (`lower_line`)."""
    e = unwrap(stamp, arrive, wrap)
    c, s = lower_line(e, np.asarray(arrive, float) - e)
    return e * (1 + s) + c


def rotations(pose: np.ndarray) -> np.ndarray:
    """(n, 3, 3) the plate's attitude per pose [x, y, z mm, roll, pitch, yaw deg]: Rz(yaw) Ry(pitch) Rx(roll) (kin/crank.py pose_rotation)."""
    p = np.asarray(pose, float)
    return Rotation.from_euler("ZYX", p[:, [5, 4, 3]], degrees=True).as_matrix()


def _k(win: float, dt: float) -> int:
    return max(5, int(round(win / dt)) | 1)


@dataclass(frozen=True)
class Motion:
    """The plate's motion from the encoders' poses on a uniform grid, unsmoothed (central differences: exact to (ω dt)²/12 in the
    plate's band), and the one filter (`filt`, a Savitzky-Golay window `win`) that both it and the IMU's data go through before they are
    compared: one linear filter on both sides, so a smoothing never reads as a sensor error."""

    t: np.ndarray  # (n,) host s
    pose: np.ndarray  # (n, 6)
    R: np.ndarray  # (n, 3, 3)
    w: np.ndarray  # (n, 3) rad/s, body
    al: np.ndarray  # (n, 3) rad/s², body
    acc: np.ndarray  # (n, 3) m/s², the origin's, base
    win: float = WIN

    @property
    def dt(self) -> float:
        return float(self.t[1] - self.t[0])

    def filt(self, x: np.ndarray) -> np.ndarray:
        from scipy.signal import (
            savgol_filter,
        )  # lazy: scipy.signal (+ stats, ~64 MB) stays off the hub's startup; only a fit that smooths needs it

        return savgol_filter(np.asarray(x, float), _k(self.win, self.dt), 2, axis=0)

    def data(self, t: np.ndarray, v: np.ndarray, tau: float) -> np.ndarray:
        """The IMU's samples (times t, host s mapped) at the grid's times + tau, through `filt`: what the grid's model is compared with."""
        return self.filt(np.column_stack([np.interp(self.t + tau, t, v[:, j]) for j in range(v.shape[1])]))


def motion(t: np.ndarray, pose: np.ndarray, win: float = WIN) -> Motion:
    """The plate's rate, its derivative and the origin's acceleration from poses on a uniform grid `t` (s)."""
    t, pose = np.asarray(t, float), np.asarray(pose, float)
    R = rotations(pose)
    rel = (Rotation.from_matrix(R[:-1]).inv() * Rotation.from_matrix(R[1:])).as_rotvec() / np.diff(t)[
        :, None
    ]  # body rate, at the midpoints
    mid = (t[:-1] + t[1:]) / 2
    w = np.column_stack([np.interp(t, mid, rel[:, j]) for j in range(3)])
    al = np.gradient(w, t, axis=0)
    acc = np.gradient(np.gradient(pose[:, :3] * 1e-3, t, axis=0), t, axis=0)
    return Motion(t, pose, R, w, al, acc, win)


def holds(m: Motion, rate: float = HOLD_RATE, least: float = HOLD_MIN) -> list[tuple[float, float]]:
    """(start, end) host s of the stretches where the plate is still (the encoders' rate, filtered, under `rate` for at least `least`
    s), each trimmed by a window at both ends."""
    still = np.linalg.norm(m.filt(m.w), axis=1) < rate
    out, i, n = [], 0, len(still)
    while i < n:
        if still[i]:
            j = i
            while j < n and still[j]:
                j += 1
            a, b = m.t[i] + m.win, m.t[j - 1] - m.win
            if b - a >= least:
                out.append((float(a), float(b)))
            i = j
        else:
            i += 1
    return out


@dataclass(frozen=True)
class GyroFit:
    tau: float  # s: the IMU's lag behind its mapped time
    A: np.ndarray  # (3, 3) the sensor's axes in the plate's frame
    k: np.ndarray  # (3,) sensitivity (1 + error)
    b: np.ndarray  # (3,) rad/s bias
    rms: float  # rad/s residual
    corr: float  # the |rate| cross-correlation's peak (how alike the two are, before any fit)
    n: int
    sd: dict  # posterior sd: tau s, rot rad (about the CAD frame's axes: near ROT_TOL = not excited), k (near KG_TOL = not excited), b rad/s
    gains_held: bool = (
        False  # the gains are the datasheet's centre, not fitted: not every turn is pinned (GAIN_TURN_SD, #364)
    )


def _inner(m: Motion, t: np.ndarray, span: float) -> np.ndarray:
    """The grid's points whose ±span neighbourhood lies in the IMU's record."""
    return (m.t - span > t[0] + m.win) & (m.t + span < t[-1] - m.win)


def corr_len(e: np.ndarray) -> float:
    """Samples per independent one in the residual `e` (n, k): its integrated autocorrelation time (1 + 2 Σ ρ, summed to the first ρ ≤ 0),
    the largest of its columns. A residual the model leaves (the plate's backlash and flex the FK does not have) keeps its sign for
    the motion's own period, seconds: counted as white, it would outweigh any prior (12-05 c1205h: 2.3 °/s of it against 1.4 °/s of motion)."""
    out = 1.0
    for x in np.asarray(e, float).T:
        x = x - x.mean()
        n = len(x)
        f = np.fft.rfft(x, 2 * n)
        ac = np.fft.irfft(f * np.conj(f))[:n]
        if ac[0] <= 0:
            continue
        rho = ac / ac[0]
        neg = np.flatnonzero(rho <= 0)
        out = max(out, 1.0 + 2.0 * float(rho[1 : neg[0] if len(neg) else n].sum()))
    return out


ROT_TOL = np.radians(5.0)  # the module on the plate, placed and screwed by hand: the CAD's frame within this (1 σ)
KG_TOL = 0.03  # the gyro's sensitivity, its tolerance (MPU-6500 datasheet: ±3%)
GAIN_TURN_SD = (
    ROT_TOL / 4
)  # a gain is fitted only when every turn's posterior sd is under this (the record excites every axis); else the
# gains are held at the datasheet's centre (#364). Measured: 12-05 imu-1205h (one chirp; turns 1.8°, 0.13°, 0.11°) gave gains 0.91 and 0.79
# on sensor y, z, against 0.993 and 0.999 from 12-05 g (every leg) and 0.993 and 0.986 from the 12-07 sweep (turns ≤ 0.15°)


def _lag(fw: np.ndarray, seen, b0: np.ndarray, span: float) -> tuple[float, float]:
    """(τ s, the peak correlation): the lag at which the two |rates| (the gyro's about its bias `b0`, `seen(τ)`; the encoders' `fw`) correlate
    best within ±span, the mount-invariant estimate (a parabola through the peak: sub-ms)."""
    xn = np.linalg.norm(fw, axis=1)
    xc = xn - xn.mean()
    grid = np.arange(-span, span, 1e-3)
    c = np.empty(len(grid))
    for i, tau in enumerate(grid):
        y = np.linalg.norm(seen(tau) - b0, axis=1)
        yc = y - y.mean()
        c[i] = float(xc @ yc / np.sqrt((xc @ xc) * (yc @ yc) + 1e-300))
    i = int(np.argmax(c))
    v = parabola_vertex(-c, i)  # None (the span's edge): only the MAP fit's start, which moves τ on
    return float(grid[i]) + 1e-3 * (v or 0.0), float(c[i])


def fit_gyro(ms: Motion | Sequence[Motion], t: np.ndarray, w: np.ndarray, A0: np.ndarray, span: float = 0.5) -> GyroFit:
    """The gyro against the encoders' rates: τ from the cross-correlation of the two |rates| (invariant to the mount), then τ, the mount
    (the CAD's mount, turned by a rotvec), k and b by MAP: the data's residual over its own rms, one sample per smoothing window
    (the residuals' correlation), and the priors' terms. `t` (host s, mapped), `w` (n, 3) rad/s raw; `span` s: the τ searched either way.
    Several motions are fitted as one (one τ, mount, k, b): a motion that turns the plate about one axis pins the mount about the other
    two only (12-05 imu-1205g: single-axis chirps' own mounts 2.4–9.0° from the one all of them pin, which is 2.0° from the CAD's)."""
    ms = [ms] if isinstance(ms, Motion) else list(ms)
    t, w = np.asarray(t, float), np.asarray(w, float)
    keeps = [_inner(m, t, span) for m in ms]
    fw = np.concatenate([m.filt(m.w)[k] for m, k in zip(ms, keeps, strict=True)])

    def seen(tau: float) -> np.ndarray:
        return np.concatenate([m.data(t, w, tau)[k] for m, k in zip(ms, keeps, strict=True)])

    b0 = seen(0.0).mean(
        axis=0
    )  # (the rates' mean over records that return to where they began is the bias: ∫ω is the net turn)
    tau0, corr0 = _lag(fw, seen, b0, span)
    A0 = np.asarray(A0, float)

    def data(p):
        tau = p[0]
        rv = p[1:4]
        k = p[4:7]
        b = p[7:10]
        return (k * (fw @ (A0 @ Rotation.from_rotvec(rv).as_matrix())) + b - seen(tau)).ravel()

    def resid(p, s):
        return np.concatenate([data(p) / s, p[1:4] / ROT_TOL, (p[4:7] - 1.0) / KG_TOL])

    p0 = np.concatenate([[tau0], np.zeros(3), np.ones(3), b0])
    xs = np.concatenate([[1e-3], [1e-2] * 3, [1e-2] * 3, [1e-2] * 3])
    centre = np.concatenate(
        [[0.0], np.zeros(3), np.ones(3), np.zeros(3)]
    )  # (the prior's centre: the CAD's frame, k = 1, rate bias free)

    def solve(pin: np.ndarray, x0: np.ndarray, s: float):
        """The least squares over the unpinned parameters, the pinned ones held at the prior's centre: (all ten, the solver's result)."""
        free = np.flatnonzero(~pin)

        def full(z):
            p = np.where(pin, centre, x0)
            p[free] = z
            return p

        def res(z):
            p = full(z)
            return np.concatenate([data(p) / s, p[1:4] / ROT_TOL, (p[4:7] - 1.0) / KG_TOL])

        out = least_squares(res, np.asarray(x0, float)[free], x_scale=xs[free])
        return full(out.x), out

    def weight(
        p,
    ) -> float:  # the data weighed by the residual it leaves, counted by its correlation (a weight from a fit that held the mount
        # would carry the mount's error)
        e = data(p)
        return float(np.sqrt(np.mean(e**2)) * np.sqrt(max(ms[0].win / ms[0].dt, corr_len(e.reshape(-1, 3)))))

    pin = np.zeros(10, bool)
    p, r = solve(pin, p0, 1.0)  # (a first pass, the priors near weightless: what the data alone leaves)
    for _ in range(2):
        p, r = solve(pin, p, weight(p))
    sd = _sd(r, pin)
    gains_held = not bool(np.all(sd[1:4] < GAIN_TURN_SD))  # (a gain is fitted only when every turn is pinned: #364)
    if gains_held:
        pin[4:7] = True
        for _ in range(2):
            p, r = solve(pin, p, weight(p))
        sd = _sd(r, pin)
    Af = A0 @ Rotation.from_rotvec(p[1:4]).as_matrix()
    rms = float(np.sqrt(np.mean(data(p) ** 2)))
    return GyroFit(
        float(p[0]),
        Af,
        p[4:7],
        p[7:10],
        rms,
        corr0,
        len(fw),
        {"tau": sd[0], "rot": sd[1:4], "k": sd[4:7], "b": sd[7:10]},
        gains_held,
    )


def _sd(res, pin: np.ndarray) -> np.ndarray:
    """Each parameter's posterior sd from the solver's Jacobian (the unpinned ones; NaN when singular); a pinned gain reports its prior's sd."""
    sd = np.full(10, np.nan)
    try:
        j = np.asarray(res.jac)
        sd[~pin] = np.sqrt(np.clip(np.diag(np.linalg.inv(j.T @ j)), 0, None))
    except np.linalg.LinAlgError:
        pass
    sd[4:7] = np.where(pin[4:7], KG_TOL, sd[4:7])
    return sd


@dataclass(frozen=True)
class StaticFit:
    """The accelerometer at rest: gravity only, no encoder differenced (the holds' means)."""

    level: np.ndarray  # (2,) rad: the base's tilt against gravity (rotvec x, y)
    k: np.ndarray  # (3,) sensitivity
    b: np.ndarray  # (3,) g
    rms: float  # g, per hold mean
    sd: dict  # each block's sigma
    tilt: (
        np.ndarray
    )  # (holds,) rad: each hold's angle between the vertical the IMU reads and the one the encoders' attitude says
    n: int  # holds


@dataclass(frozen=True)
class LeverFit:
    r: np.ndarray  # (3,) mm: the IMU's place in the plate's frame
    sd: np.ndarray  # (3,) mm
    rms: float  # g
    n: int


def _sigma(res) -> np.ndarray:
    dof = max(1, res.fun.size - res.x.size)
    try:
        return np.sqrt(np.clip(np.diag(np.linalg.inv(res.jac.T @ res.jac)), 0, None) * float(res.fun @ res.fun) / dof)
    except np.linalg.LinAlgError:
        return np.full(res.x.size, np.nan)


def hold_means(m: Motion, t: np.ndarray, f: np.ndarray, tau: float, spans: list) -> tuple[np.ndarray, np.ndarray]:
    """Per hold: the plate's attitude (the encoders', its mean) and the IMU's mean specific force (its samples in the hold, lagged τ)."""
    R, fm = [], []
    for a, b in spans:
        i = (m.t >= a) & (m.t <= b)
        j = (t >= a + tau) & (t <= b + tau)
        if i.any() and j.sum() > 10:
            R.append(Rotation.from_matrix(m.R[i]).mean().as_matrix())
            fm.append(np.asarray(f, float)[j].mean(axis=0))
    return np.array(R).reshape(-1, 3, 3), np.array(fm).reshape(-1, 3)


K_TOL = 0.03  # the accelerometer's sensitivity, its initial tolerance (MPU-6500 datasheet: ±3%)


def fit_static(R: np.ndarray, f: np.ndarray, A: np.ndarray, k_tol: float = K_TOL) -> StaticFit:
    """Level, sensitivity and bias from the holds: f = k ⊙ (Aᵀ Rᵀ v) + b (A the gyro's: one die; a mount of its own would be bias to
    first order at rest: a turn of the vertical in the sensor's frame). Level is told from bias only as the plate turns: the vertical
    stays in the base's frame, a bias in the sensor's, so the holds must tilt and turn (yaw) the plate both ways."""

    def vert(lv):
        return Rotation.from_rotvec([lv[0], lv[1], 0.0]).apply(EZ)

    def resid(p, w=0.0):
        up = np.einsum("nji,j->ni", R, vert(p[0:2]))
        return np.concatenate([(p[2:5] * (up @ A) + p[5:8] - f).ravel(), w * (p[2:5] - 1.0) / k_tol])

    p0 = np.concatenate([np.zeros(2), np.ones(3), np.zeros(3)])
    first = least_squares(resid, p0)
    w = float(
        np.sqrt(np.mean(first.fun**2))
    )  # (the datasheet's prior on k, in the holds' own residual: the axis gravity stays along,
    res = least_squares(
        lambda p: resid(p, w), first.x
    )  # the board's x up, varies by 1 − cos 15° = 3%: its k and b are one at these tilts)
    lv, k, b = res.x[0:2], res.x[2:5], res.x[5:8]
    sd = _sigma(res)
    up = np.einsum("nji,j->ni", R, vert(lv))
    seen = ((f - b) / k) @ A.T  # the vertical the IMU reads, in the plate's frame
    seen /= np.linalg.norm(seen, axis=1, keepdims=True)
    tilt = np.arccos(np.clip(np.einsum("ij,ij->i", seen, up), -1, 1))
    return StaticFit(
        lv,
        k,
        b,
        float(np.sqrt(np.mean(res.fun[: f.size] ** 2))),
        {"level": sd[0:2], "k": sd[2:5], "b": sd[5:8]},
        tilt,
        len(f),
    )


def _cross(v: np.ndarray) -> np.ndarray:
    """(n, 3, 3) the cross-product matrices of (n, 3)."""
    z = np.zeros(len(v))
    return np.stack(
        [
            np.stack([z, -v[:, 2], v[:, 1]], -1),
            np.stack([v[:, 2], z, -v[:, 0]], -1),
            np.stack([-v[:, 1], v[:, 0], z], -1),
        ],
        1,
    )


@dataclass(frozen=True)
class Terms:
    """The specific force at the IMU's place in the plate's frame, filtered, as what it is linear in: s = lin + Rt v + M r (g; v the
    true vertical in the base's frame, r m), each term already through `filt` (one linear filter: it commutes with the sum)."""

    lin: np.ndarray  # (n, 3): filt(Rᵀ ä) / g0
    Rt: np.ndarray  # (n, 3, 3): filt(Rᵀ)
    M: np.ndarray  # (n, 3, 3): filt([α]× + [ω]×²) / g0

    def at(self, level, r_mm) -> np.ndarray:
        v = Rotation.from_rotvec([level[0], level[1], 0.0]).apply(EZ)
        return self.lin + self.Rt @ v + self.M @ (np.asarray(r_mm, float) * 1e-3)


def terms(m: Motion) -> Terms:
    Rt = np.transpose(m.R, (0, 2, 1))
    W = _cross(m.w)
    n = len(m.t)
    return Terms(
        m.filt(np.einsum("nij,nj->ni", Rt, m.acc)) / G0,
        m.filt(Rt.reshape(n, 9)).reshape(n, 3, 3),
        m.filt((_cross(m.al) + W @ W).reshape(n, 9)).reshape(n, 3, 3) / G0,
    )


def fit_lever(m: Motion, t: np.ndarray, f: np.ndarray, tau: float, A: np.ndarray, st: StaticFit, r0) -> LeverFit:
    """The IMU's place on the plate from the motion: the tangential and centripetal accelerations (α × r, ω × (ω × r)) are the part of
    the specific force that grows with r; the rest (gravity, level, sensitivity, bias: `st`) is the holds'. The encoders' second
    differences are the noise here (their quantisation, double-differenced), so it is fitted where it is seen, not jointly with what
    the holds see cleanly."""
    t, f = np.asarray(t, float), np.asarray(f, float)
    keep = _inner(m, t, abs(tau) + m.win)
    T = terms(m)
    T = Terms(T.lin[keep], T.Rt[keep], T.M[keep])
    fo = (m.data(t, f, tau)[keep] - st.b) / st.k @ A.T  # the specific force, in the plate's frame

    def resid(r):
        return (T.at(st.level, r) - fo).ravel()

    res = least_squares(resid, np.asarray(r0, float), x_scale=5.0)
    return LeverFit(res.x, _sigma(res), float(np.sqrt(np.mean(res.fun**2))), int(keep.sum()))


def angle(A: np.ndarray, B: np.ndarray) -> float:
    """rad between two frames."""
    return float(np.linalg.norm(Rotation.from_matrix(A.T @ B).as_rotvec()))
