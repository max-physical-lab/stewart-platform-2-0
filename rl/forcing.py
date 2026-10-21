"""A level's F(t) on the ball, per MuJoCo substep, for every env at once (numba; rl/disturb.py's semantics).

Per host tick (the canonical grid of rl/disturb.py `series`) the OU state advances (its normal from rl/crng.py at
counter 2·tick + axis) and the acceleration is evaluated at the tick's midpoint; every substep of the tick carries
it as a force on the ball's center (world frame): m(1 + k)·a_d horizontally (a rolling ball's a_d = F/(m(1 + k))),
m·a_z vertically. An impulse due in the tick is a force m·Δv/h over the tick's first substep (h its length): the
velocity jump of a free ball, landing within one substep of its time.
"""

from __future__ import annotations

import math

import numba
import numpy as np

from source.jitcache import fresh

from .crng import normal

fresh(__file__)


@numba.njit(cache=True, parallel=True, nogil=True)
def forcing(imp_t, imp_dv, push_t0, push_t1, push_a, push_turn, ou_sigma, ou_tau, ou_seed, sin_a, sin_f0, sin_df,
            sin_ph, sin_dir, base_a, base_f, base_dir, tick0, per, sub, tick, ou, mass, k, out):
    """out (B, per·sub, 3) N: the ball's force over the step's substeps; ou (B, 2) advanced in place."""
    B = out.shape[0]
    h = tick / sub
    for e in numba.prange(B):
        m_h = mass[e] * (1 + k[e])
        a_ou = math.exp(-tick / ou_tau[e])
        s_ou = ou_sigma[e] * math.sqrt(1 - a_ou * a_ou)
        for j in range(per):
            ti = tick0[e] + j
            for ax in range(2):
                ou[e, ax] = a_ou * ou[e, ax] + s_ou * normal(np.uint64(ou_seed[e]), 2 * ti + ax)
            t = (ti + 0.5) * tick
            ax_, ay_, az_ = ou[e, 0], ou[e, 1], 0.0
            for q in range(push_t0.shape[1]):
                if push_t0[e, q] <= t < push_t1[e, q]:
                    r = push_turn[e, q] * (t - push_t0[e, q])
                    c, s = math.cos(r), math.sin(r)
                    ax_ += c * push_a[e, q, 0] - s * push_a[e, q, 1]
                    ay_ += s * push_a[e, q, 0] + c * push_a[e, q, 1]
                    az_ += push_a[e, q, 2]
            for q in range(sin_a.shape[1]):
                amp = sin_a[e, q] * math.sin(2 * math.pi * (sin_f0[e, q] * t + 0.5 * sin_df[e, q] * t * t) + sin_ph[e, q])
                ax_ += amp * math.cos(sin_dir[e, q])
                ay_ += amp * math.sin(sin_dir[e, q])
            b = -base_a[e] * math.sin(2 * math.pi * base_f[e] * t)
            ax_ += b * math.cos(base_dir[e])
            ay_ += b * math.sin(base_dir[e])
            kx = ky = kz = 0.0
            t_lo = ti * tick
            for q in range(imp_t.shape[1]):
                if t_lo <= imp_t[e, q] < t_lo + tick:
                    kx += imp_dv[e, q, 0]
                    ky += imp_dv[e, q, 1]
                    kz += imp_dv[e, q, 2]
            for s_ in range(sub):
                i = j * sub + s_
                out[e, i, 0] = m_h * ax_ * 1e-3
                out[e, i, 1] = m_h * ay_ * 1e-3
                out[e, i, 2] = mass[e] * az_ * 1e-3
                if s_ == 0:
                    out[e, i, 0] += mass[e] * kx * 1e-3 / h
                    out[e, i, 1] += mass[e] * ky * 1e-3 / h
                    out[e, i, 2] += mass[e] * kz * 1e-3 / h
    return out


def apply(lv, tick0, per, sub, tick, ou, mass, k, out):
    """forcing() on a Levels of the batch's rows."""
    return forcing(lv.imp_t, lv.imp_dv, lv.push_t0, lv.push_t1, lv.push_a, lv.push_turn, lv.ou_sigma, lv.ou_tau,
                   lv.ou_seed, lv.sin_a, lv.sin_f0, lv.sin_df, lv.sin_ph, lv.sin_dir, lv.base_a, lv.base_f, lv.base_dir,
                   tick0, per, sub, tick, ou, mass, k, out)
