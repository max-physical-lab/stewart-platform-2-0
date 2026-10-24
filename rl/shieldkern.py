"""The shield's numba kernels (rl/shield.py has the policy: what it enforces, the envelope, the `Shield` class).

Apart from shield.py so the kernel closure (source/closure.py, what the shared numba cache is keyed to) does not reach
the modules that read assets and the environment at import (catching/machine.py, rl/law.py): the guards in
tests/test_jitcache_guard.py.
"""

from __future__ import annotations

import math

import numba
import numpy as np

from balance.kinkernel import _core
from source.jitcache import fresh
from space.ik import solve_legs
from space.ikpose import targets
from space.limits import _any as ranges_violated

fresh(__file__)

RHO = 150.0  # mm per rad of the cover's measure m(d) = |d_xyz| + ρ·Σ|d_angle| (motion_space.json err.rho), here per deg below
SECTOR_TOL = 1.0  # deg of push azimuth (catching/tiltcap.py)
HOME_TOL = 1e-6  # mm (catching/tiltcap.py)

@numba.njit(cache=True, inline="always")
def lean(roll, pitch):
    """(θ deg, φ rad): the plate normal n = (sin p, −sin r·cos p)'s angle from vertical and its push direction."""
    r, p = roll * math.pi / 180, pitch * math.pi / 180
    n0, n1 = math.sin(p), -math.sin(r) * math.cos(p)
    return math.degrees(math.asin(min(math.hypot(n0, n1), 1.0))), math.atan2(n1, n0)


@numba.njit(cache=True)
def cap_at(x, y, z, phi, zs, azs, ds, cap, hm):
    """deg: the certified tilt at (x, y, z) toward push φ: the least of the bracketing nodes and push sectors (the pose's own, and its
    neighbour within SECTOR_TOL of the border), never interpolated (catching/tiltcap.py `caps`, claude/tilt-guard's rule); 0 outside the
    table; at the certified home pose exactly (hm: x, y, z, HOME_TOL) the cone's cap."""
    nz, na, nd, S = cap.shape
    if abs(x - hm[0]) <= HOME_TOL and abs(y - hm[1]) <= HOME_TOL and abs(z - hm[2]) <= HOME_TOL:
        return hm[3]
    d = math.hypot(x, y)
    if z < zs[0] or z > zs[nz - 1] or d > ds[nd - 1]:
        return 0.0
    i = min(max(np.searchsorted(zs, z) - 1, 0), nz - 2)
    astep = azs[1] - azs[0]
    j = int((math.degrees(math.atan2(y, x)) % 360.0) // astep) % na
    k0 = min(max(np.searchsorted(ds, d, side="right") - 1, 0), nd - 1)  # pyright: ignore[reportArgumentType]  # numba: int64 scalar
    k1 = min(k0 + (1 if d > ds[k0] else 0), nd - 1)
    f = phi / (2 * math.pi / S)
    s0 = int(math.floor(f))
    fr, tol = f - s0, math.radians(SECTOR_TOL) / (2 * math.pi / S)
    sn = (s0 - 1 if fr < tol else s0 + 1 if fr > 1 - tol else s0) % S
    s0 = s0 % S
    out = np.inf
    for a in (i, i + 1):
        for b in (j, (j + 1) % na):
            for k in (k0, k1):
                out = min(out, cap[a, b, k, s0], cap[a, b, k, sn])
    return out


@numba.njit(cache=True)
def joints_ok(pose, center, K, sel, lo, hi, cand, ok):
    """Every leg closes and each crank angle (rad) is inside [lo, hi]."""
    _core(pose, center, K, cand, ok)
    for i in range(K.shape[0]):
        if not ok[i]:
            return False
        q = cand[sel[i], i]
        if q < lo[i] or q > hi[i]:
            return False
    return True


@numba.njit(cache=True)
def legs_ok(pose, G):
    """Every leg's joint vector at the pose closes (space/ik.py, the tracked branch from the home joints) and every joint is
    inside its swept range (space/limits.py `_any`: the table and its partners)."""
    center, MR, Mt, P, W, lower, upper, d0, rod, pivot, c, e1, e2, ref, branch, prev, rows, slack, _flag = G
    Rp, tp, Rt, tt = np.empty((1, 3, 3)), np.empty((1, 3)), np.empty((1, 6, 3, 3)), np.empty((1, 6, 3))
    targets(pose.reshape(1, 6), center, MR, Mt, Rp, tp, Rt, tt)
    q, ok, br, flip, res = np.empty((1, 6, 6)), np.empty((1, 6), np.bool_), np.empty((1, 6), np.int64), np.empty((1, 6), np.bool_), np.empty((1, 6, 3))
    solve_legs(P, W, lower, upper, d0, rod, pivot, c, e1, e2, ref, Rt, tt, prev, branch, q, ok, br, flip, res)
    for i in range(6):
        if not ok[0, i]:
            return False
    return not ranges_violated(q[0], slack, False, rows, True)


@numba.njit(cache=True)
def project_one(pose, base, lim, zs, azs, ds, cap, hm, center, K, sel, lo, hi, G, out):
    """pose (6) -> out (7: the pose, then 1 where `flag` mode left a pose outside the joints) and the clip's size.
    lim: x, y, z lo/hi, yaw max."""
    cand, ok = np.empty((2, K.shape[0])), np.empty(K.shape[0], np.bool_)
    for i in range(6):
        out[i] = pose[i]
    out[6] = 0.0
    out[0] = min(max(out[0], lim[0]), lim[1])
    out[1] = min(max(out[1], lim[2]), lim[3])
    out[2] = min(max(out[2], lim[4]), lim[5])
    out[5] = min(max(out[5], -lim[6]), lim[6])
    th, phi = lean(out[3], out[4])
    c = cap_at(out[0], out[1], out[2], phi, zs, azs, ds, cap, hm)
    if th > c:  # the tilt scaled (roll and pitch together: φ kept) to the cap, read again where it lands
        r0, p0 = out[3], out[4]
        a, b = 0.0, 1.0
        for _ in range(24):
            m = 0.5 * (a + b)
            t, ph = lean(r0 * m, p0 * m)
            if t <= cap_at(out[0], out[1], out[2], ph, zs, azs, ds, cap, hm):
                a = m
            else:
                b = m
        out[3], out[4] = r0 * a, p0 * a
    x = out[:6]
    if G[18][0] == 1:  # flag mode: reported, left as it is
        if not (joints_ok(x, center, K, sel, lo, hi, cand, ok) and legs_ok(x, G)):
            out[6] = 1.0
    elif not (joints_ok(x, center, K, sel, lo, hi, cand, ok) and legs_ok(x, G)):  # pulled to the safe pose along the line
        p1 = out[:6].copy()
        a, b = 0.0, 1.0
        for _ in range(24):
            m = 0.5 * (a + b)
            q = base + m * (p1 - base)
            if joints_ok(q, center, K, sel, lo, hi, cand, ok) and legs_ok(q, G):
                a = m
            else:
                b = m
        for i in range(6):
            out[i] = base[i] + a * (p1[i] - base[i])
    d = 0.0
    for i in range(3):
        d += abs(out[i] - pose[i])
    for i in range(3, 6):
        d += RHO * math.radians(abs(out[i] - pose[i]))
    return d


@numba.njit(cache=True, parallel=True, nogil=True)
def project_all(poses, base, lim, zs, azs, ds, cap, hm, center, K, sel, lo, hi, G, out, clip):
    for e in numba.prange(poses.shape[0]):
        clip[e] = project_one(poses[e], base, lim, zs, azs, ds, cap, hm, center, K, sel, lo, hi, G, out[e])
    return out
