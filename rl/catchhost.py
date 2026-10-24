"""The Catch env's host side, per env in numba: the setpoint ticks through the shield, and the camera's frames.

`catch_ticks` (before the physics): per host tick, the frames that have reached the host go into the raw history `hist`
(no filter: the policy reads what the camera gave, late and noisy), the action's setpoint is interpolated (first-order
hold over the step, or the per-tick poses given), passed through the shield (rl/shield.py project_one: the box, the certified
tilt, the joints) and kept in the ring the drives' delay and the host's belief read back (rl/catchdrive.py).
`expose3` (after it): the frames whose exposures fell in the step. The camera sees the ball's centre through the
plate's TRUE pose (balance/camkernel.py project: both acrylic slabs; its apparent diameter), pixel and diameter noise
added; the host reads it back through its BELIEF of the plate pose (the setpoint `belief_lag` earlier: host/host.py
"lagged"; the hidden level error is invisible to it) into a world point: a decoded measurement, not an estimate. A
frame is due `latency` after its exposure, stamped `stamp` off; a ball out of the image gives none (the plant's frame
without a pixel carries nothing a planner uses); the machine's own parts hiding it (balance/camera.py Sightline) are not
modeled. Frame fields: stamp, arrival, u, v, d (px), x, y, z (world mm).

Units: mm, deg, s (host side); m, rad (MuJoCo side).
"""

from __future__ import annotations

import math

import numba
import numpy as np

from balance.camkernel import diameter, point, project
from balance.kinkernel import DEG
from source.jitcache import fresh

from .shieldkern import project_one, work
from .slew import step as slew_step, work as slew_work

fresh(__file__)

RING = 128  # host ticks of setpoints kept (≥ the largest delay + belief lag + a step)
FRAMES = 16  # frames in flight per env
NF = 8  # fields of a frame
SAT_S = 0.020  # s: a stalled drive saturates this long (catching/trial.py SAT_MS) before a limit is broken


@numba.njit(cache=True, parallel=True, nogil=True)
def catch_ticks(seq, tick0, per, tick, ring, hist, fq, fn, clip, jd, lx, lv, slew, base, lim, zs, azs, ds, V, center, K, sel, lo, hi, G):
    """Every env's `per` ticks from tick0[e]: frames in, the setpoint (seq[e, j] at tick j, raw poses: mm, deg) shielded into ring; clip[e] += the shield's moves (mm + ρ·rad) summed over the ticks; jd[e] (dwell s, broken 0/1):
    how long a pose the shield's flag mode left outside the joints' ranges has stood (rl/shield.py), and SAT_S of it. slew (W, A): the
    drives' feasibility (rl/slew.py) between the shield's two passes, its state lx, lv (B, 6) the setpoint held and its rate; W ≤ 0: off."""
    B, H = seq.shape[0], hist.shape[1]
    for e in numba.prange(B):
        out, ws, ls = np.empty(7), work(), slew_work()
        for j in range(per):
            ti = tick0[e] + j
            t = ti * tick
            m = 0
            for q in range(fn[e]):
                if fq[e, q, 1] <= t + 1e-12:
                    for h in range(H - 1):
                        hist[e, h] = hist[e, h + 1]
                    hist[e, H - 1] = fq[e, q]
                    m += 1
                else:
                    break
            for q in range(m, fn[e]):
                fq[e, q - m] = fq[e, q]
            fn[e] -= m
            clip[e] += project_one(seq[e, j], base, lim, zs, azs, ds, V, center, K, sel, lo, hi, G, ws, out)
            if slew[0] > 0.0:
                slew_step(out[:6].copy(), lx[e], lv[e], tick, slew[0], slew[1], center, K, sel, ls)
                project_one(lx[e], base, lim, zs, azs, ds, V, center, K, sel, lo, hi, G, ws, out)
                for i in range(6):
                    lx[e, i] = out[i]
            jd[e, 0] = jd[e, 0] + tick if out[6] > 0 else 0.0
            if jd[e, 0] >= SAT_S:
                jd[e, 1] = 1.0
            for i in range(6):
                ring[e, ti % RING, i] = out[i]


@numba.njit(cache=True, inline="always")
def _nz(roll, pitch, yaw, out):
    """The plate normal (R's third column, kinkernel's pose_rotation) of roll, pitch, yaw (rad)."""
    sr, cr, sp, cp, sy, cy = math.sin(roll), math.cos(roll), math.sin(pitch), math.cos(pitch), math.sin(yaw), math.cos(yaw)
    out[0], out[1], out[2] = cy * sp * cr + sy * sr, sy * sp * cr - cy * sr, cp * cr


@numba.njit(cache=True, parallel=True, nogil=True)
def expose3(states, tick0, dt, nexp, fps, latency, stamp, noise, bias, drop, rng_u, rng_z, belief_lag, tick, ring, rb,
            cam, fq, fn):
    """Frames exposed in env e's step [t0, t0 + nsub·dt), t0 = tick0[e]·tick: nexp (B,) the next exposure time, advanced
    by 1/fps; rng_u (B, 8) uniforms (the drop), rng_z (B, 8, 3) standard normals (u, v, d noise; px). cam: (eye, dirv,
    right, up, cover_n, scalars [cover_t, plate_t, n, w2, h2, f]) of balance/camera.py."""
    eye, dirv, right, up, cover_n, sc = cam
    cover_t, plate_t, idx, w2, h2, f = sc[0], sc[1], sc[2], sc[3], sc[4], sc[5]
    idx2 = idx ** 2
    B, nsub = states.shape[0], states.shape[1]
    for e in numba.prange(B):
        px = np.empty(2)
        nz, nzb, p, w = np.empty(3), np.empty(3), np.empty(3), np.empty(3)
        t0 = tick0[e] * tick
        u = 0
        while nexp[e] < t0 + nsub * dt - 1e-12:
            te = nexp[e]
            kk = min(nsub - 1, max(0, int(round((te - t0) / dt)) - 1))
            q = states[e, kk]  # [t, qpos (plate x y z yaw pitch roll, ball xyz quat), qvel]
            _nz(q[1 + 5], q[1 + 4], q[1 + 3], nz)
            for i in range(3):
                p[i] = q[1 + 6 + i] * 1e3
            project(p, eye, cover_n, cover_t, nz, plate_t, idx, idx2, 20, dirv, right, up, w2, h2, f, px, False)
            seen = 0.0 <= px[0] <= 2 * w2 and 0.0 <= px[1] <= 2 * h2
            if seen and fn[e] < fq.shape[1] and rng_u[e, u] >= drop[e]:  # a dropped frame never reaches the host
                s = ring[e, int(math.floor((te - belief_lag) / tick + 1e-9)) % RING]
                _nz(s[3] * DEG, s[4] * DEG, s[5] * DEG, nzb)
                d0 = diameter(p, eye, cover_n, cover_t, nz, plate_t, idx, idx2, dirv, right, up, w2, h2, f, px[0], px[1], rb[e], False)
                u0 = px[0] + noise[e] * rng_z[e, u, 0]
                v0 = px[1] + noise[e] * rng_z[e, u, 1]
                d1 = d0 + noise[e] * rng_z[e, u, 2]
                if d1 > 0.0:
                    point(eye, cover_n, cover_t, nzb, plate_t, idx, idx2, dirv, right, up, w2, h2, f, u0, v0, d1, rb[e], False, w)
                    fr = fq[e, fn[e]]
                    fr[0], fr[1], fr[2], fr[3], fr[4] = te + stamp[e], te + latency[e], u0, v0, d1
                    fr[5], fr[6], fr[7] = w[0] + bias[e, 0], w[1] + bias[e, 1], w[2]
                    fn[e] += 1
            u = min(u + 1, rng_z.shape[1] - 1)
            nexp[e] = te + 1.0 / fps


def camera_args(rig: dict) -> tuple:
    """expose3's `cam` from rig.json (balance/camera.py Camera)."""
    from balance.camera import Camera

    c = Camera(rig)
    sc = np.array([c.cover_t, c.plate_t, c.n, c.w / 2, c.h / 2, c.f])
    return (np.ascontiguousarray(c.eye), np.ascontiguousarray(c.dir), np.ascontiguousarray(c.right), np.ascontiguousarray(c.up),
            np.ascontiguousarray(c.cover_n), sc)


__all__ = ["RING", "FRAMES", "NF", "catch_ticks", "expose3", "camera_args"]
