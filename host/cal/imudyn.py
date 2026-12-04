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
the plate (mm) and v the true vertical in the base's frame. The gyro alone fixes A_g whole (rates turn about every axis, unlike
gravity); A_a is fitted on its own and their angle checks both (one die: they agree to the chip's cross-axis error, ~1-2°).

The encoders' side is differentiated: it is smoothed (a Savitzky-Golay window `win`), and the IMU's side by the same window so that
both carry the same low-pass. Times: the IMU's stamps are the ESP's clock (unwrapped: `unwrap`), mapped to the host's by the least
arrival delay over the record (`lower_line`, NTP's minimum filter as a line: drift included); what that map leaves (the least delay
itself, the sensor's filter) is τ, fitted.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.optimize import least_squares
from scipy.signal import savgol_filter
from scipy.spatial.transform import Rotation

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
        return savgol_filter(np.asarray(x, float), _k(self.win, self.dt), 2, axis=0)

    def data(self, t: np.ndarray, v: np.ndarray, tau: float) -> np.ndarray:
        """The IMU's samples (times t, host s mapped) at the grid's times + tau, through `filt`: what the grid's model is compared with."""
        return self.filt(np.column_stack([np.interp(self.t + tau, t, v[:, j]) for j in range(v.shape[1])]))


def motion(t: np.ndarray, pose: np.ndarray, win: float = WIN) -> Motion:
    """The plate's rate, its derivative and the origin's acceleration from poses on a uniform grid `t` (s)."""
    t, pose = np.asarray(t, float), np.asarray(pose, float)
    R = rotations(pose)
    rel = (Rotation.from_matrix(R[:-1]).inv() * Rotation.from_matrix(R[1:])).as_rotvec() / np.diff(t)[:, None]  # body rate, at the midpoints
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


def _kabsch(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """A with b ≈ a A (rows): the rotation that best turns the plate's rates into the sensor's."""
    r, _ = Rotation.align_vectors(b, a)  # b = r.apply(a) = a rᵀ: A = rᵀ
    return r.as_matrix().T


def _inner(m: Motion, t: np.ndarray, span: float) -> np.ndarray:
    """The grid's points whose ±span neighbourhood lies in the IMU's record."""
    return (m.t - span > t[0] + m.win) & (m.t + span < t[-1] - m.win)


def fit_gyro(m: Motion, t: np.ndarray, w: np.ndarray, span: float = 0.5) -> GyroFit:
    """The gyro against the encoders' rates: τ from the cross-correlation of the two |rates| (invariant to the mount), A from Kabsch,
    then all of τ, A, k, b by least squares. `t` (host s, mapped), `w` (n, 3) rad/s raw; `span` s: the τ searched either way."""
    t, w = np.asarray(t, float), np.asarray(w, float)
    keep = _inner(m, t, span)
    fw = m.filt(m.w)[keep]
    b0 = m.data(t, w, 0.0)[keep].mean(axis=0)  # (the rates' mean over a record that returns to where it began is the bias: ∫ω is the net turn)
    xn = np.linalg.norm(fw, axis=1)
    xc = xn - xn.mean()
    grid = np.arange(-span, span, 1e-3)
    c = np.empty(len(grid))
    for i, tau in enumerate(grid):
        y = np.linalg.norm(m.data(t, w, tau)[keep] - b0, axis=1)
        yc = y - y.mean()
        c[i] = float(xc @ yc / np.sqrt((xc @ xc) * (yc @ yc) + 1e-300))
    i = int(np.argmax(c))
    tau0 = float(grid[i])
    if 0 < i < len(c) - 1:  # (a parabola through the peak: sub-ms)
        den = c[i - 1] - 2 * c[i] + c[i + 1]
        tau0 += 0.5 * 1e-3 * (c[i - 1] - c[i + 1]) / den if den < 0 else 0.0
    A = _kabsch(fw, m.data(t, w, tau0)[keep] - b0)

    def resid(p):
        tau, rv, k, b = p[0], p[1:4], p[4:7], p[7:10]
        return (k * (fw @ (A @ Rotation.from_rotvec(rv).as_matrix())) + b - m.data(t, w, tau)[keep]).ravel()

    p0 = np.concatenate([[tau0], np.zeros(3), np.ones(3), b0])
    r = least_squares(resid, p0, x_scale=np.concatenate([[1e-3], [1e-2] * 3, [1e-2] * 3, [1e-2] * 3]))
    Af = A @ Rotation.from_rotvec(r.x[1:4]).as_matrix()
    return GyroFit(float(r.x[0]), Af, r.x[4:7], r.x[7:10], float(np.sqrt(np.mean(r.fun**2))), float(c[i]), int(keep.sum()))


@dataclass(frozen=True)
class StaticFit:
    """The accelerometer at rest: gravity only, no encoder differenced (the holds' means)."""

    level: np.ndarray  # (2,) rad: the base's tilt against gravity (rotvec x, y)
    k: np.ndarray  # (3,) sensitivity
    b: np.ndarray  # (3,) g
    rms: float  # g, per hold mean
    sd: dict  # each block's sigma
    tilt: np.ndarray  # (holds,) rad: each hold's angle between the vertical the IMU reads and the one the encoders' attitude says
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


def fit_static(R: np.ndarray, f: np.ndarray, A: np.ndarray) -> StaticFit:
    """Level, sensitivity and bias from the holds: f = k ⊙ (Aᵀ Rᵀ v) + b (A the gyro's: one die; a mount of its own would be bias to
    first order at rest: a turn of the vertical in the sensor's frame). Level is told from bias only as the plate turns: the vertical
    stays in the base's frame, a bias in the sensor's, so the holds must tilt and turn (yaw) the plate both ways."""

    def vert(lv):
        return Rotation.from_rotvec([lv[0], lv[1], 0.0]).apply(EZ)

    def resid(p, w=0.0):
        up = np.einsum("nji,j->ni", R, vert(p[0:2]))
        return np.concatenate([(p[2:5] * (up @ A) + p[5:8] - f).ravel(), w * (p[2:5] - 1.0) / K_TOL])

    p0 = np.concatenate([np.zeros(2), np.ones(3), np.zeros(3)])
    first = least_squares(resid, p0)
    w = float(np.sqrt(np.mean(first.fun**2)))  # (the datasheet's prior on k, in the holds' own residual: the axis gravity stays along,
    res = least_squares(lambda p: resid(p, w), first.x)  # the board's x up, varies by 1 − cos 15° = 3%: its k and b are one at these tilts)
    lv, k, b = res.x[0:2], res.x[2:5], res.x[5:8]
    sd = _sigma(res)
    up = np.einsum("nji,j->ni", R, vert(lv))
    seen = ((f - b) / k) @ A.T  # the vertical the IMU reads, in the plate's frame
    seen /= np.linalg.norm(seen, axis=1, keepdims=True)
    tilt = np.arccos(np.clip(np.einsum("ij,ij->i", seen, up), -1, 1))
    return StaticFit(lv, k, b, float(np.sqrt(np.mean(res.fun[: f.size] ** 2))), {"level": sd[0:2], "k": sd[2:5], "b": sd[5:8]}, tilt, len(f))


def _cross(v: np.ndarray) -> np.ndarray:
    """(n, 3, 3) the cross-product matrices of (n, 3)."""
    z = np.zeros(len(v))
    return np.stack([np.stack([z, -v[:, 2], v[:, 1]], -1), np.stack([v[:, 2], z, -v[:, 0]], -1), np.stack([-v[:, 1], v[:, 0], z], -1)], 1)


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
    return Terms(m.filt(np.einsum("nij,nj->ni", Rt, m.acc)) / G0, m.filt(Rt.reshape(n, 9)).reshape(n, 3, 3), m.filt((_cross(m.al) + W @ W).reshape(n, 9)).reshape(n, 3, 3) / G0)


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
