"""The shield's numba kernels (catching/shield.py has the policy: what it enforces, the envelope, the `Shield` class).

Apart from shield.py so the kernel closure (source/closure.py, what the shared numba cache is keyed to) does not reach
the modules that read assets and the environment at import (catching/machine.py, rl/law.py): the guards in
tests/test_jitcache_guard.py.

Two caps: `cap_at`, the table's rule (the least of the bracketing nodes and push sectors: what a pose is certified to), kept as
the reference; `cap_under`, what the shield enforces: the node grid `V` (catching/shield.py under_envelope: every node at most the
least-of-brackets cap of every cell around it, then made Lipschitz along the grid's edges) read multilinearly in z, azimuth, d
and piecewise linearly in the push direction. It is ≤ cap_at everywhere and continuous, so a setpoint sliding across a
cell border never sees its tilt cut in one tick (the cliff 8° → 0° at a table edge was one, a 1600°/s step).
"""

from __future__ import annotations

import math

import numba
import numpy as np

from balance.kinkernel import _core
from source.jitcache import fresh
from space.ik import _work as ik_work, solve_leg
from space.ikpose import targets
from space.limits import _any as ranges_violated

fresh(__file__)

RHO = 150.0  # mm per rad of the cover's measure m(d) = |d_xyz| + ρ·Σ|d_angle| (motion_space.json err.rho), here per deg below
SECTOR_TOL = 1.0  # deg of push azimuth (catching/tiltcap.py)
HOME_TOL = 1e-6  # mm (catching/tiltcap.py)
PASSES = 8  # tilt cap and joints alternated at most this often (a joint pull moves x, y, z: the cap there is read again)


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


@numba.njit(cache=True, inline="always")
def _push(V, a, b, k, phi):
    """Node (a, b, k)'s cap toward push φ: flat at the least of the two sectors within SECTOR_TOL of a border (cap_at reads both
    there), linear from there to the sector's own value at its middle."""
    S = V.shape[3]
    w = 2 * math.pi / S
    f = phi / w
    s = int(math.floor(f))
    u = (f - s) * w
    s = s % S
    tol, mid = math.radians(SECTOR_TOL), 0.5 * w
    if u < tol:
        return min(V[a, b, k, (s - 1) % S], V[a, b, k, s])
    if u > w - tol:
        return min(V[a, b, k, s], V[a, b, k, (s + 1) % S])
    if u <= mid:
        lo = min(V[a, b, k, (s - 1) % S], V[a, b, k, s])
        return lo + (V[a, b, k, s] - lo) * (u - tol) / (mid - tol)
    hi = min(V[a, b, k, s], V[a, b, k, (s + 1) % S])
    return V[a, b, k, s] + (hi - V[a, b, k, s]) * (u - mid) / (w - tol - mid)


@numba.njit(cache=True)
def cap_under(x, y, z, phi, zs, azs, ds, V):
    """deg: the enforced cap at (x, y, z) toward push φ (the module doc): V read multilinearly; 0 outside the table (V is 0 on its
    outer z and d nodes, so the cap is continuous across the table's border)."""
    nz, na, nd, _ = V.shape
    d = math.hypot(x, y)
    if z <= zs[0] or z >= zs[nz - 1] or d >= ds[nd - 1]:
        return 0.0
    i = min(max(np.searchsorted(zs, z) - 1, 0), nz - 2)
    tz = (z - zs[i]) / (zs[i + 1] - zs[i])
    astep = azs[1] - azs[0]
    az = math.degrees(math.atan2(y, x)) % 360.0
    j = int(az // astep) % na
    ta = min(max((az - j * astep) / astep, 0.0), 1.0)
    j1 = (j + 1) % na
    k = min(max(np.searchsorted(ds, d, side="right") - 1, 0), nd - 2)  # pyright: ignore[reportArgumentType]  # numba: int64 scalar
    td = min(max((d - ds[k]) / (ds[k + 1] - ds[k]), 0.0), 1.0)
    out = 0.0
    for a, wa in ((i, 1 - tz), (i + 1, tz)):
        for b, wb in ((j, 1 - ta), (j1, ta)):
            for c, wc in ((k, 1 - td), (k + 1, td)):
                w = wa * wb * wc
                if w > 0.0:
                    out += w * _push(V, a, b, c, phi)
    return out


@numba.njit(cache=True)
def cap_under_any(x, y, z, zs, azs, ds, V):
    """deg: `cap_under` toward the least push (any direction). Its push direction part is piecewise linear in φ with the same breakpoints
    for every node (flat within SECTOR_TOL of a border, linear to the sector's middle), so the minimum over φ is at a border or a middle."""
    S = V.shape[3]
    w = 2 * math.pi / S
    out = np.inf
    for s in range(S):
        out = min(out, cap_under(x, y, z, s * w, zs, azs, ds, V), cap_under(x, y, z, (s + 0.5) * w, zs, azs, ds, V))
    return out


@numba.njit(cache=True)
def caps_under_any(poses, zs, azs, ds, V, out):
    """out[i] = cap_under_any at poses[i] (x, y, z first)."""
    for i in range(poses.shape[0]):
        out[i] = cap_under_any(poses[i, 0], poses[i, 1], poses[i, 2], zs, azs, ds, V)


@numba.njit(cache=True)
def caps_under(poses, phis, zs, azs, ds, V, out):
    """out[i] = cap_under at poses[i] (x, y, z first) toward push phis[i] (rad): what the tick's shield lets that pose tilt toward its own push."""
    for i in range(poses.shape[0]):
        out[i] = cap_under(poses[i, 0], poses[i, 1], poses[i, 2], phis[i], zs, azs, ds, V)


@numba.njit(cache=True)
def work():
    """The scratch one projection uses (allocated once per env or pose, not per tick)."""
    return (np.empty((2, 6)), np.empty(6, np.bool_), np.empty(6), np.empty((1, 3, 3)), np.empty((1, 3)), np.empty((1, 6, 3, 3)),
            np.empty((1, 6, 3)), np.empty((6, 6)), np.empty((6, 3)), ik_work())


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
def legs_ok_w(pose, G, ws):
    """Every leg's joint vector at the pose closes (space/ik.py, the tracked branch from the home joints) and every joint is
    inside its swept range (space/limits.py `_any`: the table and its partners). ws: work()."""
    center, MR, Mt, P, W, lower, upper, d0, rod, pivot, c, e1, e2, ref, branch, prev, rows, slack, _flag = G
    Rp, tp, Rt, tt, q, res, ikw = ws[3], ws[4], ws[5], ws[6], ws[7], ws[8], ws[9]
    targets(pose.reshape(1, 6), center, MR, Mt, Rp, tp, Rt, tt)
    for i in range(6):
        ok, _, _ = solve_leg(P[i], W[i], lower[i], upper[i], d0[i], rod[i], pivot[i], c[i], e1[i], e2[i], ref[i], Rt[0, i], tt[0, i],
                             prev[0, i], branch[i], q[i], ikw, res[i])
        if not ok:
            return False
    return not ranges_violated(q, slack, False, rows, True)


@numba.njit(cache=True)
def legs_ok(pose, G):
    return legs_ok_w(np.ascontiguousarray(pose), G, work())


@numba.njit(cache=True, inline="always")
def _fits(x, center, K, sel, lo, hi, G, ws):
    return joints_ok(x, center, K, sel, lo, hi, ws[0], ws[1]) and legs_ok_w(x, G, ws)


@numba.njit(cache=True, inline="always")
def _cap_tilt(out, zs, azs, ds, V):
    """The tilt scaled (roll and pitch together: φ kept) to the cap at out's x, y, z, read again where it lands."""
    th, phi = lean(out[3], out[4])
    if th <= cap_under(out[0], out[1], out[2], phi, zs, azs, ds, V):
        return
    r0, p0 = out[3], out[4]
    a, b = 0.0, 1.0
    for _ in range(30):
        m = 0.5 * (a + b)
        t, ph = lean(r0 * m, p0 * m)
        if t <= cap_under(out[0], out[1], out[2], ph, zs, azs, ds, V):
            a = m
        else:
            b = m
    out[3], out[4] = r0 * a, p0 * a


@numba.njit(cache=True)
def admits(x, lim, zs, azs, ds, V, center, K, sel, lo, hi, G, ws) -> bool:
    """x (6) already inside the shield: project_one would leave it as it is (the box, the certified tilt, the joints)."""
    if not (lim[0] <= x[0] <= lim[1] and lim[2] <= x[1] <= lim[3] and lim[4] <= x[2] <= lim[5] and abs(x[5]) <= lim[6]):
        return False
    th, phi = lean(x[3], x[4])
    return th <= cap_under(x[0], x[1], x[2], phi, zs, azs, ds, V) and _fits(x, center, K, sel, lo, hi, G, ws)


@numba.njit(cache=True)
def project_one(pose, base, lim, zs, azs, ds, V, center, K, sel, lo, hi, G, ws, out):
    """pose (6) -> out (7: the pose, then 1 where `flag` mode left a pose outside the joints) and the clip's size.
    lim: x, y, z lo/hi, yaw max. The tilt cap and the joints alternate (a pull toward the safe pose `base` moves x, y, z and
    the cap there) until both hold, at most PASSES times; else the safe pose."""
    for i in range(6):
        out[i] = pose[i]
    out[6] = 0.0
    x, p1 = out[:6], ws[2]
    if G[18][0] == 1:  # flag mode (a planner the plant runs unshielded): the joints reported, the pose left as it is
        if not _fits(x, center, K, sel, lo, hi, G, ws):
            out[6] = 1.0
    else:
        out[0] = min(max(out[0], lim[0]), lim[1])
        out[1] = min(max(out[1], lim[2]), lim[3])
        out[2] = min(max(out[2], lim[4]), lim[5])
        out[5] = min(max(out[5], -lim[6]), lim[6])
        done = False
        for _ in range(PASSES):
            _cap_tilt(out, zs, azs, ds, V)
            if _fits(x, center, K, sel, lo, hi, G, ws):
                done = True
                break
            for i in range(6):  # pulled to the safe pose along the line
                p1[i] = out[i]
            a, b = 0.0, 1.0
            for _ in range(24):
                m = 0.5 * (a + b)
                for i in range(6):
                    x[i] = base[i] + m * (p1[i] - base[i])
                if _fits(x, center, K, sel, lo, hi, G, ws):
                    a = m
                else:
                    b = m
            for i in range(6):
                out[i] = base[i] + a * (p1[i] - base[i])
        if not done:
            th, phi = lean(out[3], out[4])
            if not (th <= cap_under(out[0], out[1], out[2], phi, zs, azs, ds, V) and _fits(x, center, K, sel, lo, hi, G, ws)):
                for i in range(6):
                    out[i] = base[i]
    d = 0.0
    for i in range(3):
        d += abs(out[i] - pose[i])
    for i in range(3, 6):
        d += RHO * math.radians(abs(out[i] - pose[i]))
    return d


@numba.njit(cache=True, parallel=True, nogil=True)
def project_all(poses, base, lim, zs, azs, ds, V, center, K, sel, lo, hi, G, out, clip):
    for e in numba.prange(poses.shape[0]):
        clip[e] = project_one(poses[e], base, lim, zs, azs, ds, V, center, K, sel, lo, hi, G, work(), out[e])
    return out
