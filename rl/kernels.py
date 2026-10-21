"""The env's per-step work over the batch, in numba: the host's ticks, the actuator inputs, the camera's frames.

One policy step = `per` host ticks = per·sub MuJoCo substeps. Before the
physics (`pose_ticks`; rl/tilt.py host_ticks for the tilt ablation), per env and tick:
frames that have reached the host are read into the filter (rl/kf.py
correct), the filter is advanced to the tick with the ball acceleration of
the pose the host expects (balance/estimator.py ball_accel of the setpoint
through the first-order lag `kf_lag`), and the action's setpoint is kept
in a ring (the drives' delay and the host's belief read it back); the drive
(rl/drivekern.py) turns the ring into each substep's actuator inputs. After the physics, `expose` renders the frames
whose exposures fell in the step: the ball's center read onto the plate
through the host's belief (the setpoint `belief_lag` earlier: host/host.py
"lagged") plus pixel noise in mm, due at the host `latency` later.

Units: mm, deg, s (host side); m, rad (MuJoCo side).
"""

from __future__ import annotations

import math

import numba
import numpy as np

from balance.estimator import G_MM
from balance.kinkernel import DEG, fma
from source.jitcache import fresh

from .kf import correct, predict

fresh(__file__)

RING = 128  # host ticks of setpoints kept (≥ the largest delay + belief lag + a step)
FRAMES = 16  # frames in flight per env


@numba.njit(cache=True, inline="always")
def ball_accel(roll, pitch, k):
    """balance/estimator.py ball_accel for yaw 0: plate-frame (x, y) mm/s²."""
    r, p = roll * DEG, pitch * DEG
    cr, sr, cp, sp = math.cos(r), math.sin(r), math.cos(p), math.sin(p)
    g0 = fma(-sp, -G_MM, fma(0.0 * cp, 0.0, cp * 0.0))
    g1 = fma(cp * sr, -G_MM, fma(0.0 * sp * sr + cr, 0.0, (sp * sr - 0.0 * cr) * 0.0))
    return g0 / (1 + k), g1 / (1 + k)


@numba.njit(cache=True, parallel=True, nogil=True)
def pose_ticks(start, target, tick0, per, tick, k, kf_lag, expd, ring, fq, fn, hist, kfa):
    """Every env's `per` ticks from tick0[e]: frames in (into the filter and the raw history `hist` (B, H, 4):
    exposure stamp, arrival, x, y, newest last), the filter advanced, the setpoint into ring: from start (B, 6)
    to target (B, 6) in `per` equal steps, at target on the last (start = target: held)."""
    B, H = target.shape[0], hist.shape[1]
    for e in numba.prange(B):
        for j in range(per):
            ti = tick0[e] + j
            t = ti * tick
            m = 0
            for q in range(fn[e]):
                if fq[e, q, 1] <= t + 1e-12:
                    correct(e, fq[e, q, 0], fq[e, q, 2], fq[e, q, 3], *kfa)
                    for h in range(H - 1):
                        hist[e, h] = hist[e, h + 1]
                    hist[e, H - 1] = fq[e, q]
                    m += 1
                else:
                    break
            for q in range(m, fn[e]):
                fq[e, q - m] = fq[e, q]
            fn[e] -= m
            dt = t - kfa[2][e]
            a0, a1 = ball_accel(expd[e, 0], expd[e, 1], k)
            predict(e, t, a0, a1, *kfa)
            if kf_lag > 0 and dt > 0:
                g = 1 - math.exp(-dt / kf_lag)
                prev = ring[e, (ti - 1) % RING]
                expd[e, 0] += (prev[3] - expd[e, 0]) * g
                expd[e, 1] += (prev[4] - expd[e, 1]) * g
            ring[e, ti % RING] = start[e] + (target[e] - start[e]) * ((j + 1) / per)
            if kf_lag <= 0:
                expd[e, 0], expd[e, 1] = target[e, 3], target[e, 4]


@numba.njit(cache=True)
def plate_local(q, center, top, rb, out):
    """Ball center in the plate frame (mm; z = gap of its bottom over the top) from qpos (plate joints, ball)."""
    yaw, pitch, roll = q[3], q[4], q[5]
    cr, sr, cp, sp, cy, sy = math.cos(roll), math.sin(roll), math.cos(pitch), math.sin(pitch), math.cos(yaw), math.sin(yaw)
    R = ((cy * cp, cy * sp * sr - sy * cr, cy * sp * cr + sy * sr),
         (sy * cp, sy * sp * sr + cy * cr, sy * sp * cr - cy * sr),
         (-sp, cp * sr, cp * cr))
    d0 = q[6] * 1e3 - (center[0] + q[0] * 1e3)
    d1 = q[7] * 1e3 - (center[1] + q[1] * 1e3)
    d2 = q[8] * 1e3 - (center[2] + q[2] * 1e3)
    for i in range(3):
        out[i] = R[0][i] * d0 + R[1][i] * d1 + R[2][i] * d2
    out[2] -= top + rb
    return out


@numba.njit(cache=True, parallel=True, nogil=True)
def truth(S, qadr, center, top, rb, out):
    """out (B, 3): every env's ball in its plate frame (plate_local) from states S (B, nstate)."""
    for e in numba.prange(S.shape[0]):
        q = np.empty(9)
        for j in range(9):
            q[j] = S[e, qadr + j]
        plate_local(q, center, top, rb, out[e])
    return out


@numba.njit(cache=True, parallel=True, nogil=True)
def expose(states, qadr, tick0, dt, nexp, fps, latency, stamp, noise, bias, drop, rng_u, belief_lag, tick, ring, center, top, rb, rng_z, fq, fn):
    """Frames exposed in env e's step [t0, t0 + nsub·dt), t0 = tick0[e]·tick: nexp (B,) the next exposure time,
    advanced by 1/fps; each frame's reading = the ball's center in the plate frame of the host's belief + noise
    (rng_z: standard normals, (B, 8, 2)) + `bias` (the camera calibration error), stamped `stamp` off its exposure;
    dropped with probability drop[e] (rng_u: uniforms, (B, 8))."""
    B, nsub = states.shape[0], states.shape[1]
    for e in numba.prange(B):
        loc = np.empty(3)
        q = np.empty(9)
        t0 = tick0[e] * tick
        u = 0
        while nexp[e] < t0 + nsub * dt - 1e-12:
            te = nexp[e]
            kk = min(nsub - 1, max(0, int(round((te - t0) / dt)) - 1))
            for j in range(9):
                q[j] = states[e, kk, qadr + j]
            sp = ring[e, int(math.floor((te - belief_lag) / tick + 1e-9)) % RING]  # host/host.py "lagged": the setpoint then
            r, p = sp[3] * DEG, sp[4] * DEG
            q[0], q[1], q[2], q[3], q[4], q[5] = sp[0] * 1e-3, sp[1] * 1e-3, sp[2] * 1e-3, sp[5] * DEG, p, r
            plate_local(q, center, top, rb, loc)
            if fn[e] < fq.shape[1] and rng_u[e, u] >= drop[e]:  # a dropped frame never reaches the host
                f = fq[e, fn[e]]
                f[0], f[1] = te + stamp[e], te + latency[e]
                f[2], f[3] = loc[0] + bias[e, 0] + noise[e] * rng_z[e, u, 0], loc[1] + bias[e, 1] + noise[e] * rng_z[e, u, 1]
                fn[e] += 1
            u = min(u + 1, rng_z.shape[1] - 1)
            nexp[e] = te + 1.0 / fps
