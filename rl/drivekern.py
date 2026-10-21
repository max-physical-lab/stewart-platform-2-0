"""The drive over a policy step for every env (numba): setpoints in, the plate's trajectory out as actuator inputs.

Per env and MuJoCo substep: each crank's F5 target is the setpoint (pose ring, host ticks) in force `delay` earlier
(the command delay plus the leg's), linearized, r = Jq·(pose − base); rl/cascade.py drive_step advances the six
drives INNER times; the plate's pose, rate and acceleration follow from the cranks, x = base + Jx·q (Jx = Jq⁻¹),
and become the plate joints' inputs: a stiff tracker (rl/model.py: kp = M·ω_t², kv = 2M·ω_t) aimed at
x + (2/ω_t)·ẋ (its damping then pulls toward ẋ, not 0) plus the feedforward force M·ẍ: the plate follows the
drive's trajectory within ẍ/ω_t² while the ball's contact sees a real moving body.
Per env DR (rl/dr.py drive): kp, kv, ceiling, inertia scales and the legs' delays.
"""

from __future__ import annotations

import math

import numba
import numpy as np

from source.jitcache import fresh

from .cascade import drive_step

fresh(__file__)

INNER = 6  # drive steps per MuJoCo substep (6.25e-4 s → 1.04e-4, the servo's DT)
OMEGA_T = 500.0  # rad/s: the plate's tracker (ω_t·h = 0.31 at 1600 Hz, explicit Euler stable)
RING = 128


@numba.njit(cache=True, parallel=True, nogil=True)
def drive(ring, tick0, per, sub, tick, base, level, jq, jx, q, qd, delay, kp, kv, vcap, amax, dw, acc_t, brk_t, minv,
          ceil_s, inert_s, g, n_gear, j0, pidx, si, m_pose, out, load, rs, qs):
    """out (B, per·sub, ≥ 12): columns 0–5 the trackers' targets, 6–11 the feedforward forces (joint order, SI);
    q, qd (B, 6) crank state in place. delay (B, 6) s; kp, kv, ceil_s, inert_s (B,) per env scales; level (B, 2) deg
    the hidden zero error on roll, pitch (the drives carry it: the plate sits that far off every setpoint); load (B,)
    out: the step's mean of rl/cascade.py drive_step's torque use (the wear and heat proxy). rs (B, 6, K): the
    substeps at whose end each drive's encoder is read (rl/encoder.py; -1 none), qs the crank angles read there."""
    B, ns = out.shape[0], per * sub
    h = tick / sub
    hi = h / INNER
    lead = 2.0 / OMEGA_T
    for e in numba.prange(B):
        r = np.empty(6)
        qdd = np.zeros(6)
        mi = minv / inert_s[e]
        at = acc_t * ceil_s[e]
        bt = brk_t * ceil_s[e]
        ld = 0.0
        for s in range(ns):
            t = tick0[e] * tick + s * h
            for k in range(6):
                i = int(math.floor((t - delay[e, k]) / tick + 1e-9))
                sp = ring[e, i % RING]
                acc = 0.0
                for d in range(6):
                    off = level[e, 0] if d == 3 else (level[e, 1] if d == 4 else 0.0)
                    acc += jq[k, d] * (sp[d] + off - base[d]) * si[d]
                r[k] = acc
            for _ in range(INNER):
                ld += drive_step(q[e], qd[e], qdd, r, hi, kp[e], kv[e], vcap, amax * ceil_s[e], dw, at, bt, mi, g, n_gear, j0)
            for k in range(6):
                for j in range(rs.shape[2]):
                    if rs[e, k, j] == s:
                        qs[e, k, j] = q[e, k]
            for jn in range(6):
                d = pidx[jn]
                x = v = a = 0.0
                for k in range(6):
                    x += jx[d, k] * q[e, k]
                    v += jx[d, k] * qd[e, k]
                    a += jx[d, k] * qdd[k]
                out[e, s, jn] = base[d] * si[d] + x + lead * v
                out[e, s, 6 + jn] = m_pose[d] * a
        load[e] = ld / (ns * INNER)
    return out


def no_reads(B: int) -> tuple[np.ndarray, np.ndarray]:
    """drive's rs, qs for a caller that reads no encoders."""
    return np.full((B, 6, 1), -1, np.int64), np.zeros((B, 6, 1))


def frame(law: dict) -> tuple[np.ndarray, np.ndarray]:
    """(Jq, Jx): crank rad per pose SI unit and back, at the base."""
    jq = np.asarray(law["jq"], float)
    return jq, np.linalg.inv(jq)
