"""The stream filter's per-tick arithmetic (host/rules/setpoint.py) as numba kernels,
bit for bit what the numpy version computed (800 Hz: the numpy one cost 55 µs a
tick, 44 ms of every sim second, on the session thread; this one 6 µs).

Bit-identical means the same operations in the same order, no fastmath. Every
elementwise step is IEEE, the same in numpy and here; the reductions are numpy's
BLAS (Accelerate on the Mac), whose order is written out below as it was measured
(tests/test_setpoint_kernel.py pins both against numpy on this machine's BLAS):
  A·u (6×6 · 6)   per row, lanes e = {0, 2, 4} and o = {1, 3, 5}:
                  e = fma(a₂, u₂, a₀u₀) + a₄u₄, o likewise, row = e + o
  S·Vᵀ (600×6·6×6) per element, a chain of fused multiply-adds from the left:
                  fma(s₅, v₅, … fma(s₁, v₁, s₀v₀))
(a ±0 sum may differ in sign from BLAS's when every product is a zero; all of its
uses take |·|.) Not `@`, and no array made inside a loop (space/ik.py's rule:
BLAS's call costs ~0.5 µs on a 3×3, a small array ~50 ns).

The pose-space budget at the setpoint (host/rules/plan.py Local) comes as one flat pack:
J, A, VA = Vᵀ·A, Vᵀ in memory (so a row of products runs over the legs: SIMD) and
room, at the offsets below."""

from __future__ import annotations

from collections.abc import Callable
from typing import cast

import numba
import numpy as np
from llvmlite import ir
from numba.extending import intrinsic

from host.base.linkvocab import N
from source.jitcache import fresh

fresh(__file__)

BRAKE_MIN = 0.1  # of the room
# `over` = the fastest crank rate / W, from the clamped v of the last tick: 1 ± a few ulp at the cap, because the non-braking branch
# scales v to exactly W. Brake only above 1 + OVER_EPS, so the branch never depends on the last bit of a sum (issue #331). Derivation,
# measured on tests/kernel_inputs.py setpoint_run (216 near-cap ticks): the sum-order noise of `over` is at most 5·2⁻⁵²·max(Σ|J_ik v_k|/|d_i|)
# = 5·2⁻⁵²·1.15 ≈ 1.3e-15 (the worst observed difference between numpy's, reversed and exact sums: 4.4e-16 = 2 ulp), and the histogram of
# |over − 1| has no tick between 1e-15 and 1e-10. 1e-12 sits in that empty band, ~800× above the noise bound. An overshoot of 1e-12 is
# below every quantity the filter acts on: 1e-12·W rate units (4e-11 at W 40), 1e-12·C of brake room (C 1 mm), and the speed the
# non-braking branch keeps is within W(1 + OVER_EPS) either way. The smallest real tolerance is the budget's own drift, 2 % per REFRESH.
OVER_EPS = 1e-12
SHAPE = 0.8  # of the acceleration the room allows along the error: the share the shaped approach (shape_accel) decelerates at, the
# rest left for the velocity loop's own catch-up. Swept 11-30 (synthetic room 2000/200, steps 3–100 mm, ωn 50/75): at 1.0 it runs
# past the target (0.03–2.0 mm), at 0.9 and 0.8 never; 0.9 is < 1 % faster, so 0.8 keeps the margin (tests/test_setpoint_reversal.py)
SNAP = 1e-4  # mm, deg: closer than this and slower than MOVING: at the target
MOVING = 1e-3  # mm/s, deg/s: faster than this on some axis is still on its way
J0, A0, VA0, VT0, R0 = 0, 36, 72, 108, 144  # offsets in the pack: J, A, VA (6×6, rows), Vᵀ (k, leg), room (6)
PACK = 150
SCRATCH = 30


def pack(J, A, VA, V, room) -> np.ndarray:
    """A Local's arrays as the kernels read them."""
    return np.concatenate(
        [
            np.ascontiguousarray(J).ravel(),
            np.ascontiguousarray(A).ravel(),
            np.ascontiguousarray(VA).ravel(),
            np.ascontiguousarray(V.T).ravel(),
            room,
        ]
    )


@intrinsic
def _fma_intrinsic(typingctx, x, y, z):
    """x·y + z with one rounding (numba has no math.fma)."""

    def codegen(context, builder, signature, args):
        f64 = ir.DoubleType()
        return builder.call(
            builder.module.declare_intrinsic("llvm.fma", [f64], ir.FunctionType(f64, [f64, f64, f64])), args
        )

    return numba.float64(numba.float64, numba.float64, numba.float64), codegen


_fma = cast(Callable[[float, float, float], float], _fma_intrinsic)  # numba drops the typingctx argument


@numba.njit(cache=True, error_model="numpy")
def _gemv(P, o, u, out):
    for r in range(N):
        b = o + N * r
        e = _fma(P[b + 2], u[2], P[b] * u[0]) + P[b + 4] * u[4]
        q = _fma(P[b + 3], u[3], P[b + 1] * u[1]) + P[b + 5] * u[5]
        out[r] = e + q


@numba.njit(cache=True, error_model="numpy")
def _cap(d, cap, s_max):
    """The largest s ≤ s_max with d_i·s ≤ cap_i (host/rules/setpoint.py `_cap`): `cap` an array."""
    m = np.inf
    for i in range(N):
        if d[i] > 0:
            r = cap[i] / d[i]
            if r < m:
                m = r
    return m if m < s_max else s_max


@numba.njit(cache=True, error_model="numpy")
def _fit(P, u, W, s_max, d):
    """The largest s ≤ s_max with |J·u|_i·s ≤ W for every i (`_fit` with w_cap = W)."""
    _gemv(P, J0, u, d)
    m = np.inf
    for i in range(N):
        x = abs(d[i])
        if x > 0:
            r = W / x
            if r < m:
                m = r
    return m if m < s_max else s_max


@numba.njit(cache=True, error_model="numpy")
def _peak(P, y, a, pk, c):
    """Local.peak(a) into pk: each drive's peak |α_cmd| after a step to pose acceleration a."""
    _gemv(P, A0, a, pk)
    _gemv(P, VA0, a, c)
    m0 = m1 = m2 = m3 = m4 = m5 = 0.0
    for t in range(y.shape[0]):
        s0, s1, s2, s3, s4, s5 = (
            y[t, 0] * c[0],
            y[t, 1] * c[1],
            y[t, 2] * c[2],
            y[t, 3] * c[3],
            y[t, 4] * c[4],
            y[t, 5] * c[5],
        )
        r = abs(
            _fma(
                s5,
                P[VT0 + 30],
                _fma(s4, P[VT0 + 24], _fma(s3, P[VT0 + 18], _fma(s2, P[VT0 + 12], _fma(s1, P[VT0 + 6], s0 * P[VT0])))),
            )
        )
        m0 = r if r > m0 else m0
        r = abs(
            _fma(
                s5,
                P[VT0 + 31],
                _fma(
                    s4, P[VT0 + 25], _fma(s3, P[VT0 + 19], _fma(s2, P[VT0 + 13], _fma(s1, P[VT0 + 7], s0 * P[VT0 + 1])))
                ),
            )
        )
        m1 = r if r > m1 else m1
        r = abs(
            _fma(
                s5,
                P[VT0 + 32],
                _fma(
                    s4, P[VT0 + 26], _fma(s3, P[VT0 + 20], _fma(s2, P[VT0 + 14], _fma(s1, P[VT0 + 8], s0 * P[VT0 + 2])))
                ),
            )
        )
        m2 = r if r > m2 else m2
        r = abs(
            _fma(
                s5,
                P[VT0 + 33],
                _fma(
                    s4, P[VT0 + 27], _fma(s3, P[VT0 + 21], _fma(s2, P[VT0 + 15], _fma(s1, P[VT0 + 9], s0 * P[VT0 + 3])))
                ),
            )
        )
        m3 = r if r > m3 else m3
        r = abs(
            _fma(
                s5,
                P[VT0 + 34],
                _fma(
                    s4,
                    P[VT0 + 28],
                    _fma(s3, P[VT0 + 22], _fma(s2, P[VT0 + 16], _fma(s1, P[VT0 + 10], s0 * P[VT0 + 4]))),
                ),
            )
        )
        m4 = r if r > m4 else m4
        r = abs(
            _fma(
                s5,
                P[VT0 + 35],
                _fma(
                    s4,
                    P[VT0 + 29],
                    _fma(s3, P[VT0 + 23], _fma(s2, P[VT0 + 17], _fma(s1, P[VT0 + 11], s0 * P[VT0 + 5]))),
                ),
            )
        )
        m5 = r if r > m5 else m5
    for i, m in enumerate((m0, m1, m2, m3, m4, m5)):
        x = abs(pk[i])
        pk[i] = x if x >= m else m


@numba.njit(cache=True, error_model="numpy")
def is_still(x, v, target):
    """No velocity and exactly at the target: nothing for the filter to do."""
    for i in range(N):
        if v[i] != 0 or x[i] != target[i]:
            return False
    return True


@numba.njit(cache=True, error_model="numpy")
def shape_accel(x, v, target, P, y, AC, w2, tw, a, pk, c, u):
    """The spring's acceleration into a: ωn²·e − 2ωn·v (e = target − x) near the target; past e_lin = A/p² (p = ωn/2, A = SHAPE of
    the acceleration the room and the crank's cap allow along e) the velocity it pulls toward, p·e, becomes √(2A(|e| − e_lin/2))·ê
    (ArduPilot's sqrt_controller: the approach the room can stop). A step the room caps is otherwise a linear spring held to a
    fraction of its pull: it reaches the target at a speed it cannot stop and runs past it (9.4 mm on a 30 mm step at ωn 50,
    room 2000). pk, c, u: scratch."""
    nn = 0.0
    for i in range(N):
        u[i] = target[i] - x[i]
        nn += u[i] * u[i]
    n = np.sqrt(nn)
    if n > 0:
        for i in range(N):
            u[i] = u[i] / n
        _peak(P, y, u, pk, c)
        A = SHAPE * _fit(P, u, AC, _cap(pk, P[R0 : R0 + N], np.inf), c)
        p = tw * 0.25
        lin = A / (p * p)
        if n > lin:
            g = np.sqrt(2 * A * (n - lin / 2)) / n
            for i in range(N):
                a[i] = tw * (g * (target[i] - x[i]) - v[i])
            return
    for i in range(N):
        a[i] = w2 * (target[i] - x[i]) - tw * v[i]


@numba.njit(cache=True, error_model="numpy")
def step(x, v, target, P, y, W, C, AC, w2, tw, dt, nx, nv, S, braking):
    """One filter step (host/rules/setpoint.py `StreamFilter.at`): x, v -> nx, nv. S: scratch. braking: a target flipped behind the stream
    while it moved (StreamFilter.set): the step brakes v to a stop at the room, never through zero, instead of the spring.
    AC: the crank's own acceleration cap (rad/s², the transmission's cap): every step's |J·a| is held to it besides the drives' room."""
    if is_still(x, v, target):  # a = 0 and v = 0: the step below ends in the snap to the target, without the work
        for i in range(N):
            nx[i], nv[i] = target[i], 0.0
        return
    a, pk, c, vn = S[0:6], S[6:12], S[12:18], S[18:24]
    over = 1 / _fit(P, v, W, np.inf, a)  # the fastest crank rate, in W
    hot = over > 1 + OVER_EPS  # at the cap (within OVER_EPS) is not over: the clamp leaves v exactly there (OVER_EPS)
    if hot or braking:  # brake: dv = −s·v·dt with A·(s·v) at what the chatter leaves, stopping at W
        # (or, braking, to a stop: the room of the servo's peak, never through zero)
        _peak(P, y, v, pk, c)
        left = S[24:30]
        excess = (over - 1) * C if hot else 0.0
        for i in range(N):
            lo, hi = BRAKE_MIN * P[R0 + i], P[R0 + i] - excess
            left[i] = lo if lo >= hi else hi
        s = _fit(P, v, AC, _cap(pk, left, np.inf), c)  # the crank's cap on the brake's J·(s·v)
        f = 1 - s * dt
        if hot:
            f = max(f, 1 / over)  # (the larger: f on a tie, as before)
        elif f < 0:
            f = 0.0
        for i in range(N):
            nv[i] = v[i] * f
            nx[i] = x[i] + nv[i] * dt
        return
    shape_accel(x, v, target, P, y, AC, w2, tw, a, pk, c, vn)
    _peak(P, y, a, pk, c)
    s = _fit(P, a, AC, _cap(pk, P[R0 : R0 + N], 1.0), c)  # the room, then the crank's cap
    for i in range(N):
        vn[i] = v[i] + s * a[i] * dt
    f = _fit(P, vn, W, 1.0, pk)
    for i in range(N):
        vn[i] *= f
    if dt > 0:  # the cap turns v (uniform scaling): the step it makes, rechecked;
        # a blend of two velocities within W stays within W
        for i in range(N):
            a[i] = (vn[i] - v[i]) / dt
        _peak(P, y, a, pk, c)
        s = _fit(P, a, AC, _cap(pk, P[R0 : R0 + N], 1.0), c)  # the room, then the crank's cap
        for i in range(N):
            vn[i] = v[i] + s * a[i] * dt
    moving = False
    far = 0.0
    for i in range(N):
        nv[i] = vn[i]
        nx[i] = x[i] + vn[i] * dt
        moving = moving or abs(vn[i]) > MOVING
        d = abs(target[i] - nx[i])
        far = d if d > far else far
    if not moving and far < SNAP:  # arrived: exactly, so still (it stalled ULPs short, the budget refreshed 125/s)
        for i in range(N):
            nx[i], nv[i] = target[i], 0.0


def warm() -> None:
    """Compile (the first run on this tree) or load the kernels now, not on a session's first tick."""
    z = np.zeros(N)
    step(
        z,
        z,
        z,
        np.zeros(PACK),
        np.zeros((1, N)),
        1.0,
        1.0,
        1.0,
        1.0,
        1.0,
        0.0,
        np.empty(N),
        np.empty(N),
        np.empty(SCRATCH),
        False,
    )
    is_still(z, z, z)
