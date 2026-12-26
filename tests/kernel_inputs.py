"""Platform-independent inputs and runners for the kernels that call no libm (control/kfkernel.py, hw/camkernel.py,
host/rules/setpoint_kernel.py): the output of each is the same bits on every platform, so one shared golden pins it
(tests/goldens.py, `golden(name, got, shared=True)`).

Three things keep the inputs platform-independent, and each one is what a per-platform golden would be paying for:
  - the generator is written out here (splitmix64 on Python ints), not numpy's: numpy does not promise a Generator's
    stream across releases, and `normal` calls log;
  - every input is built from IEEE `+ - * / sqrt` on Python floats in a fixed order (no numpy reduction, no BLAS, no
    sin/cos/exp: Gram-Schmidt for rotations, a polynomial for the servo's catch-up);
  - the kernels are called directly, never through Camera / StreamFilter / BallKF, whose constructors take tan, exp and
    eigh (platform-dependent).
"No libm" means no call the platform's math library answers: `fma` (the kernels import it from kin/crankkernel.py) is correctly rounded by definition (IEEE 754), and the fallbacks a target without the instruction uses
(glibc's, Apple's libm) are too: an assumption the Linux CI run tests, not one these goldens prove.
Each runner returns {"digests": [sha256 of a chunk of the outputs, …], "n": cases, …stats a test can assert coverage on}.
The chunk digests localize a failure to a range of cases."""

from __future__ import annotations

import hashlib
import math
from collections import namedtuple

import numpy as np

_M = (1 << 64) - 1
_U53 = 1.0 / 9007199254740992.0  # 2**-53, exact


class Mix:
    """splitmix64: `u()` an exact double in [0, 1)."""

    def __init__(self, seed: int):
        self.s = seed & _M

    def u(self) -> float:
        self.s = (self.s + 0x9E3779B97F4A7C15) & _M
        z = self.s
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & _M
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _M
        z ^= z >> 31
        return (z >> 11) * _U53

    def span(self, lo: float, hi: float) -> float:
        return lo + (hi - lo) * self.u()

    def vec(self, n: int, lo: float, hi: float) -> list[float]:
        return [self.span(lo, hi) for _ in range(n)]


def digest(*arrays) -> str:
    h = hashlib.sha256()
    for a in arrays:
        a = np.ascontiguousarray(a, dtype="<f8")
        assert np.isfinite(a).all(), "a kernel output is not finite"
        h.update(a.tobytes())
    return h.hexdigest()


def _dot3(a, b):
    return (a[0] * b[0] + a[1] * b[1]) + a[2] * b[2]


def _unit(v):
    n = math.sqrt(_dot3(v, v))
    return [c / n for c in v]


def _cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


# ---------------------------------------------------------------- control/kfkernel.py

KF = {  # KFSpec's numbers, written out (this module builds no filter), plus a trial radius and pull SD
    "meas_mm": 0.3,
    "accel": 30.0,
    "uneven": 350.0,
    "uneven_mm": 2.5,
    "v0": 300.0,
    "level0": 240.0,
    "drag0": 120.0,
    "drag_sd": 250.0,
    "gain_sd": 0.1,
    "adapt": 0.02,
    "adapt_scale": 1.5,
    "heavy_mm": 0.6 / math.sqrt(3),
    "radius_mm": 20.0,
    "heavy": 90.0,
}
_Kf = namedtuple("_Kf", KF)


def kf_state(m: Mix) -> tuple[np.ndarray, np.ndarray]:
    """A ball anywhere the filter can have it, and a covariance (L Lᵀ, of what each number can be off by)."""
    most = (
        150.0,
        150.0,
        900.0,
        900.0,
        500.0,
        500.0,
        200.0,
        200.0,
        400.0,
        0.3,
        150.0,
        150.0,
        150.0,
        150.0,
        150.0,
        150.0,
    )
    x = np.array([m.span(-v, v) for v in most])
    x[8] = abs(x[8])
    L = [
        [m.span(-0.1, 0.1) * v if j < i else m.span(0.05, 0.3) * v * (i == j) for j in range(16)]
        for i, v in enumerate(most)
    ]
    P = np.zeros((16, 16))
    for i in range(16):
        for j in range(16):
            for k in range(min(i, j) + 1):
                P[i, j] += L[i][k] * L[j][k]
    return x, P


def kf_step(n: int = 2000, chunk: int = 500, seed: int = 11) -> dict:
    """control/kfkernel.py `step` on n states, each for a tick of the host's or for a longer one."""
    from control import kfkernel

    m, out, digests = Mix(seed), [], []
    for i in range(n):
        x, P = kf_state(m)
        dt = 1.25e-3 if m.u() < 0.5 else m.span(1e-5, 5e-2)
        kfkernel.step(x, P, m.span(-1500.0, 1500.0), m.span(-1500.0, 1500.0), dt, _Kf(**KF))
        out += [x, P]
        if (i + 1) % chunk == 0 or i + 1 == n:
            digests.append(digest(*out))
            out = []
    return {"digests": digests, "n": n}


def kf_frames(n: int = 40, chunk: int = 10, seed: int = 12) -> dict:
    """control/kfkernel.py `begin` and `seen` over n runs of 200 frames: a ball that lies for a while, then rolls as the tilt and its drag have it, and now
    and then a frame that has it elsewhere, or that is said to be blurred. What the filter had after each frame, and how often it lay."""
    from control import kfkernel

    m, out, digests, lay = Mix(seed), [], [], 0
    s = _Kf(**KF)
    for i in range(n):
        x, now, P = np.zeros(16), np.zeros(16), np.zeros((16, 16))
        k, Z = np.zeros(kfkernel.M), np.zeros((kfkernel.FRAMES, 7))
        k[kfkernel.NOISE] = 0.04
        p, v, pull = m.vec(2, -60.0, 60.0), [0.0, 0.0], m.vec(2, -200.0, 200.0)
        drag, frees, wide = m.span(0.0, 300.0), m.span(0.1, 1.2), m.span(0.05, 0.4)
        kfkernel.begin(x, P, k, Z, 0.0, p[0], p[1], 0.0, np.array([0.0, 0.0, 14400.0]), s)
        for f in range(1, 201):
            t, h = f * 0.01, 0.01 / 8
            A = np.array([[t - 0.01 + j * h, t - 0.01 + (j + 1) * h, *m.vec(2, -400.0, 400.0)] for j in range(10)])
            for _, _, a0, a1 in A[:8]:
                if t > frees:
                    speed = math.sqrt(v[0] * v[0] + v[1] * v[1]) + 1.0
                    v = [u + (a + g - drag * u / speed) * h for u, a, g in zip(v, (a0, a1), pull, strict=True)]
                    p = [q + u * h for q, u in zip(p, v, strict=True)]
            off, blur = 30.0 if m.u() < 0.01 else 0.0, m.span(0.0, 4.0) if m.u() < 0.1 else 0.0
            z0, z1 = p[0] + off + m.span(-wide, wide), p[1] + m.span(-wide, wide)
            kfkernel.seen(x, P, k, Z, A, t - 0.01, t, t, z0, z1, blur, now, s, s, False)
            lay += int(k[kfkernel.LIES])
            out += [now.copy(), x.copy(), P.copy(), k.copy()]
        if (i + 1) % chunk == 0 or i + 1 == n:
            digests.append(digest(*out))
            out = []
    return {"digests": digests, "n": n, "lay": lay}


# ---------------------------------------------------------------- hw/camkernel.py


def _same_bits(got, ref, what: str) -> None:
    assert got.dtype == ref.dtype and got.shape == ref.shape and got.tobytes() == ref.tobytes(), what


def cam_rotation(m: Mix, tilt: float):
    """A rotation (columns x, y, z) whose z is the unit of (a, b, 1), |a|, |b| < tilt: Gram-Schmidt, sqrt only."""
    z = _unit([m.span(-tilt, tilt), m.span(-tilt, tilt), 1.0])
    x0 = [1.0, m.span(-0.2, 0.2), m.span(-0.2, 0.2)]
    d = _dot3(x0, z)
    x = _unit([x0[k] - d * z[k] for k in range(3)])
    y = _cross(z, x)
    return np.array([[x[0], y[0], z[0]], [x[1], y[1], z[1]], [x[2], y[2], z[2]]])


def cam_cases(n: int = 2000, seed: int = 21):
    """n cameras, plates and points, each as (R C-ordered, R F-ordered, the arguments the kernels take as numbers)."""
    m = Mix(seed)
    for _ in range(n):
        dirv = _unit([m.span(-0.1, 0.1), m.span(-0.1, 0.1), -1.0])
        right = _unit(_cross(dirv, [0.0, 1.0, 0.0]))
        up = _cross(right, dirv)
        idx = m.span(1.45, 1.55)
        R = cam_rotation(m, 0.26)
        yield {
            "R": R,
            "eye": np.array([m.span(-30.0, 30.0), m.span(-30.0, 30.0), m.span(700.0, 900.0)]),
            "cover_n": np.array([0.0, 0.0, 1.0]),
            "cover_t": m.span(2.0, 4.0),
            "plate_t": m.span(4.0, 8.0),
            "idx": idx,
            "idx2": idx * idx,
            "dirv": np.array(dirv),
            "right": np.array(right),
            "up": np.array(up),
            "cx": 640.0,
            "cy": 480.0,
            "f": m.span(900.0, 1400.0),
            "p": np.array([m.span(-100.0, 100.0), m.span(-100.0, 100.0), m.span(120.0, 180.0)]),
            "x": np.array([m.span(-5.0, 5.0), m.span(-5.0, 5.0), m.span(60.0, 100.0)]),
            "radius": m.span(18.0, 22.0),
            "plate_top": m.span(5.0, 10.0),
            "height": m.span(0.0, 60.0),
        }


def cam_run(n: int = 2000, chunk: int = 500, seed: int = 21, twin=None) -> dict:
    """hw/camkernel project, diameter, point and backproject on n cases, the plate rotation C-ordered (its normal
    column strided) and F-ordered (contiguous): both layouts sum in another order. `twin(case, R)` -> (px, d, point,
    backprojection) from numpy (tests/test_camkernel.py, given only where it is exact: mirrors_accelerate) must give the same
    bits as the kernels for every case."""
    from hw import camkernel as ck

    out, digests, cases = [], [], 0
    for i, c in enumerate(cam_cases(n, seed)):
        for R in (c["R"], np.asfortranarray(c["R"])):
            nz = R[:, 2]
            strided = not nz.flags.c_contiguous
            args = (c["eye"], c["cover_n"], c["cover_t"], nz, c["plate_t"], c["idx"], c["idx2"])
            px = ck.project(
                c["p"], *args, 20, c["dirv"], c["right"], c["up"], c["cx"], c["cy"], c["f"], np.empty(2), strided
            ).copy()
            d = ck.diameter(
                c["p"],
                *args,
                c["dirv"],
                c["right"],
                c["up"],
                c["cx"],
                c["cy"],
                c["f"],
                px[0],
                px[1],
                c["radius"],
                strided,
            )
            pt = ck.point(
                c["eye"],
                c["cover_n"],
                c["cover_t"],
                nz,
                c["plate_t"],
                c["idx"],
                c["idx2"],
                c["dirv"],
                c["right"],
                c["up"],
                c["cx"],
                c["cy"],
                c["f"],
                px[0],
                px[1],
                d,
                c["radius"],
                strided,
                np.empty(3),
            ).copy()
            bp = ck.backproject(
                R,
                c["x"],
                c["height"],
                c["eye"],
                c["cover_n"],
                c["cover_t"],
                c["plate_t"],
                c["idx"],
                c["idx2"],
                c["dirv"],
                c["right"],
                c["up"],
                c["cx"],
                c["cy"],
                c["f"],
                px[0],
                px[1],
                c["plate_top"],
                bool(R.flags.c_contiguous),
                np.empty(3),
            ).copy()
            if twin is not None:
                for k, (got, ref) in enumerate(zip((px, np.array([d]), pt, bp), twin(c, R), strict=True)):
                    _same_bits(
                        got,
                        np.atleast_1d(np.asarray(ref, dtype=float)),
                        f"{('pixel', 'diameter', 'point', 'backprojection')[k]}, case {i}, {'F' if R.flags.f_contiguous else 'C'}-ordered",
                    )
            out += [px, np.array([d]), pt, bp]
            cases += 1
        if (i + 1) % chunk == 0 or i + 1 == n:
            digests.append(digest(*out))
            out = []
    return {"digests": digests, "n": cases}


# ---------------------------------------------------------------- host/rules/setpoint_kernel.py


def sp_pack(m: Mix, J=None):
    """A budget pack (J, A, VA, Vᵀ, room) with a plausible spread; J given: that J scaled by 1 ± 2 % (a refreshed budget)."""
    from host.rules import setpoint_kernel as kern

    N = 6
    if J is None:
        J = np.array([[(1.2 if i == j else 0.0) + m.span(-0.3, 0.3) for j in range(N)] for i in range(N)])
    else:
        J = np.array([[J[i][j] * (1.0 + m.span(-0.02, 0.02)) for j in range(N)] for i in range(N)])
    A = np.array([[m.span(0.5, 8.0) for _ in range(N)] for _ in range(N)])
    V = np.array([[m.span(-1.0, 1.0) for _ in range(N)] for _ in range(N)])
    VA = np.array(
        [
            [
                ((V[0][i] * A[0][j] + V[1][i] * A[1][j]) + (V[2][i] * A[2][j] + V[3][i] * A[3][j]))
                + (V[4][i] * A[4][j] + V[5][i] * A[5][j])
                for j in range(N)
            ]
            for i in range(N)
        ]
    )
    room = np.array(m.vec(N, 800.0, 3000.0))
    return J, kern.pack(J, A, VA, V, room), (A, V, VA, room)


def sp_catch_up(m: Mix, k: int = 600):
    """The servo's catch-up y(t) (k × 6): a polynomial that rises to 1 with an overshoot, no exp or cos."""
    sh = [m.span(0.1, 0.4) for _ in range(6)]
    return np.array(
        [
            [1.0 - ((1.0 - s) * (1.0 - s)) * (1.0 + 3.0 * s) + sh[j] * (s * (1.0 - s)) for j in range(6)]
            for s in (t / (k - 1) for t in range(k))
        ]
    )


SP_W, SP_C, SP_AC = (
    40.0,
    1.0,
    80.0,
)  # the budget's speed ceiling, chatter and crank acceleration: setpoint_run's, and the numpy twin's (tests/test_setpoint_kernel.py)


def _sp_moving(v) -> bool:
    from host.rules import setpoint_kernel as kern

    return any(abs(c) > kern.MOVING for c in v)


def _sp_retarget(m: Mix, x, v, braking: bool):
    """A new target near x; one behind the moving stream sets `braking`, as StreamFilter.set does."""
    tgt = np.array([x[k] + m.span(-30.0, 30.0) * (1.0 if k < 3 else 0.1) for k in range(6)])
    return tgt, braking or (_sp_moving(v) and sum(v[k] * (tgt[k] - x[k]) for k in range(6)) < 0)


def _sp_over(J, v) -> float:
    """The fastest crank rate in units of the ceiling, |J v|∞ / W, summed in a fixed order (the kernel's `over` to within its own sum order)."""
    return (
        max(
            abs(
                ((J[i][0] * v[0] + J[i][1] * v[1]) + (J[i][2] * v[2] + J[i][3] * v[3]))
                + (J[i][4] * v[4] + J[i][5] * v[5])
            )
            for i in range(6)
        )
        / SP_W
    )


def _sp_check(twin, j: int, got, args) -> None:
    xr, vr = twin(*args)
    _same_bits(got[0], xr, f"x, tick {j}")
    _same_bits(got[1], vr, f"v, tick {j}")


def setpoint_run(ticks: int = 6000, chunk: int = 1500, seed: int = 31, twin=None, probe=None) -> dict:
    """host/rules/setpoint_kernel.py `step` ticked `ticks` times along targets that change every ~150 ticks (a flip sets `braking`
    as StreamFilter.set does), the budget refreshed every ~7 ticks. Stats: ticks whose speed was over the cap (the braking
    branch, over > 1 + OVER_EPS), ticks at the cap (|over − 1| < 1e-9, `over` from `_sp_over`: the band the clamp leaves v in),
    ticks flagged braking. `probe(j, v, J, over)` is called before each tick's step (the brake decision's inputs, `over` as the kernel sums it).
    `twin(x, v, target, J, (A, V, VA, room), y, dt, braking)` -> (x, v) in numpy (tests/test_setpoint_kernel.py, given only where it
    is exact: mirrors_accelerate) must give the same bits as the kernel on every tick."""
    from host.rules import setpoint_kernel as kern

    N, m = 6, Mix(seed)
    J, P, parts = sp_pack(m)
    y = sp_catch_up(m)
    x, v, tgt = np.zeros(N), np.zeros(N), np.zeros(N)
    S = np.empty(kern.SCRATCH)
    out, digests, stats, braking = [], [], {"over": 0, "at_cap": 0, "braking": 0}, False
    for j in range(ticks):
        if j % 150 == 0:
            tgt, braking = _sp_retarget(m, x, v, braking)
        if j % 7 == 0:
            J, P, parts = sp_pack(m, J)
        dt = 1.0 / 800.0 if m.u() < 0.8 else m.span(1e-4, 1e-2)
        over = _sp_over(J, v)
        stats["over"] += over > 1.0 + kern.OVER_EPS
        stats["at_cap"] += abs(over - 1.0) < 1e-9
        stats["braking"] += braking
        if probe is not None:
            probe(j, v, J, over)
        nx, nv = np.empty(N), np.empty(N)
        kern.step(x, v, tgt, P, y, SP_W, SP_C, SP_AC, 50.0 * 50.0, 2.0 * 50.0, dt, nx, nv, S, braking)
        if twin is not None:
            _sp_check(twin, j, (nx, nv), (x, v, tgt, J, parts, y, dt, braking))
        x, v = nx, nv
        braking = braking and _sp_moving(v)
        out += [x.copy(), v.copy()]
        if (j + 1) % chunk == 0 or j + 1 == ticks:
            digests.append(digest(*out))
            out = []
    return {"digests": digests, "n": ticks, **{k: int(c) for k, c in stats.items()}}
