"""The drive over a Catch step for every env (numba): rl/drivekern.py's, with the plant's limit meters.

Same model (rl/cascade.py: the SERVO42D cascade on each crank, the cranks coupled through the crank-space inertia,
the speed cap vcap = the F5 field's 2500 RPM; the fitted corrections in `law`), same stream-out (the plate's pose,
rate and acceleration from the cranks → the plate joints' tracker target and feed-forward force), plus what
catching/trial.py `limits` reads off the full machine, per env across steps (`lim`, rows of FL below):
- sat: any drive at its torque ceiling (|α| = the ceiling at its speed: balance/servo.py `ceiling`) continuously for
  SAT_MS; follow: a drive's target–shaft error past 23° (motor) for OVER_MS; rpm: the crank angles the host asked at a
  tick, by their rate × the gearbox, past the F5 cap (RPM_MAX, +0.1 %). A catch that broke one is not a catch
  (the trial's `violated`): the env ends the episode there.
`step_sat` is cascade.drive_step with the saturation read (tests/test_catch_env.py pins them to one trajectory).

The crank targets are the linearization at `base` (Jq·(pose − base), as the Balance env's: rl/law.py), and the plate's
pose Jx·q (offline against the plant's full IK/FK the error stays inside the drive's own follow error over the shield's box).
"""

from __future__ import annotations

import math

import numba
import numpy as np

from source.jitcache import fresh

from .cascade import ceiling
from .drivekern import INNER, OMEGA_T, RING

fresh(__file__)

SAT_MS, OVER_MS = 20.0, 100.0  # catching/trial.py: a drive saturated this long, past 23° this long
FOLLOW = math.radians(23.0)
# lim columns: sat run (s), follow run (s), sat violated, follow violated, rpm violated, peak load, peak follow (rad), peak rpm
FL_SAT, FL_OVER, FL_VSAT, FL_VOVER, FL_VRPM, FL_LOAD, FL_ERR, FL_RPM = range(8)
NFL = 8


@numba.njit(cache=True, inline="always")
def step_sat(q, qd, qdd, r, h, kp, kv, vcap, amax, dw, acc_t, brk_t, minv, g, n_gear, j0, tau):
    """cascade.drive_step's step, plus (any drive at its ceiling, largest |target − shaft| rad (motor)): returns both."""
    sat, err = 0.0, 0.0
    for k in range(6):
        th, om = n_gear * q[k], n_gear * qd[k]
        e = n_gear * r[k] - th
        w = min(max(kp * e, -vcap), vcap)
        a = kv * (w - om)
        c = ceiling(a, om, amax, dw, acc_t, brk_t)
        if abs(a) >= 0.999 * c:
            sat = 1.0
        err = max(err, abs(e))
        a = min(max(a, -c), c)
        tau[k] = n_gear * j0 * a - g[k]
    for k in range(6):
        s = 0.0
        for m in range(6):
            s += minv[k, m] * tau[m]
        qdd[k] = s
    for k in range(6):
        qd[k] += qdd[k] * h
        q[k] += qd[k] * h
    return sat, err


@numba.njit(cache=True, parallel=True, nogil=True)
def drive(ring, tick0, per, sub, tick, base, level, jq, jx, q, qd, delay, kp, kv, vcap, amax, dw, acc_t, brk_t, minv,
          ceil_s, inert_s, g, n_gear, j0, pidx, si, m_pose, rpm_cap, out, rs, qs, lim, rlast, ilast):
    """out (B, per·sub, ≥ 12): columns 0–5 the trackers' targets, 6–11 the feed-forward forces (joint order, SI); q, qd
    (B, 6) crank state in place; delay (B, 6) s; kp, kv, ceil_s, inert_s (B,) per-env scales; level (B, 2) deg the hidden
    zero error on roll, pitch; rs, qs the encoder samples (rl/encoder.py); lim (B, NFL), rlast, ilast (B, 6): the limit
    meters' state across steps; rpm_cap the F5 field's RPM."""
    B, ns = out.shape[0], per * sub
    h = tick / sub
    hi = h / INNER
    lead = 2.0 / OMEGA_T
    rate_k = n_gear * 60.0 / (2 * math.pi)
    for e in numba.prange(B):
        r, tau = np.empty(6), np.empty(6)
        qdd = np.zeros(6)
        mi = minv / inert_s[e]
        at, bt = acc_t * ceil_s[e], brk_t * ceil_s[e]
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
                if i != ilast[e, k]:  # a new target reached the drive: the rate the host asked
                    if ilast[e, k] > 0:
                        rpm = abs(acc - rlast[e, k]) / (tick * (i - ilast[e, k])) * rate_k
                        lim[e, FL_RPM] = max(lim[e, FL_RPM], rpm)
                        if rpm > 1.001 * rpm_cap:
                            lim[e, FL_VRPM] = 1.0
                    ilast[e, k], rlast[e, k] = i, acc
            satc = 0.0
            errc = 0.0
            for _ in range(INNER):
                sat, err = step_sat(q[e], qd[e], qdd, r, hi, kp[e], kv[e], vcap, amax * ceil_s[e], dw, at, bt, mi, g, n_gear, j0, tau)
                satc, errc = max(satc, sat), max(errc, err)
                ld += sat
            lim[e, FL_LOAD] = max(lim[e, FL_LOAD], satc)
            lim[e, FL_ERR] = max(lim[e, FL_ERR], errc)
            lim[e, FL_SAT] = lim[e, FL_SAT] + h if satc > 0.0 else 0.0
            lim[e, FL_OVER] = lim[e, FL_OVER] + h if errc > FOLLOW else 0.0
            if lim[e, FL_SAT] >= SAT_MS * 1e-3:
                lim[e, FL_VSAT] = 1.0
            if lim[e, FL_OVER] > OVER_MS * 1e-3:
                lim[e, FL_VOVER] = 1.0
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
    return out
