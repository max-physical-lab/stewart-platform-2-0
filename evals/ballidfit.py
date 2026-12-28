"""What a ball is, from one played trial: the inertia ratio k, the centre-of-mass offset and the drag, with honest errors.

The model, per axis in the plate frame (mm, s), for a ball rolling without slip:

    a_ball = alpha * u + level - drag_c * v/|v| - drag_q * |v| * v + heavy(t) + relief

- u is the tangential gravity acceleration of the believed pose, g*sin(theta) (control/estimator.py
  `ball_accel` at k=0; with the balancer's yaw 0 that is G*(sin pitch, -cos pitch * sin roll)).
- alpha = 1/(1+k): k=2/5 a solid ball, k=2/3 a thin shell. Mass cancels.
- level is a constant acceleration per axis: the plate's lean the host does not know, times alpha.
- drag is rolling resistance (opposes the velocity) plus quadratic air drag.
- heavy(t) is the pull of a centre of mass off the middle: alpha*g*delta_parallel/r, where delta (in
  the ball) is carried round by the rolling itself, delta_world(t) = R(t) delta_0 with R integrated
  from the sighted velocity (omega = n x v / r). Linear in beta = alpha*delta_0; restarted every
  chunk so a radius error's phase drift cannot build up across the trial. |delta| = |beta|/alpha.
- relief is the ball's unevenness: acceleration noise correlated over the way (a few mm), not white
  in time. Errors are a cluster sandwich clustered by the way rolled (100 mm bins), so the correlation
  the way carries is in the stated error, not assumed away.

Estimation is instrumental variables (Ljung, System Identification: closed-loop identification needs
the external excitation as instrument; Soderstrom & Stoica 1983): the commanded path's acceleration
instruments for the believed tilt. In closed loop the tilt answers the relief (the balancer fights
it), so regressing the ball's acceleration on the tilt itself understates alpha; the reference does
not answer the relief. The feedforward lead (the tilt ahead of the reference) is found from the
host's own series (u against the reference), and one relative delay between the sighting clock and
the tilt clock (camera stamp plus drive lag) is read from the phase slope of the spectral
instrumental-variable ratio. Rows where the ball is slower than VMIN are dropped: there friction
holds it and the model does not apply (plant/rolling.py).

Inputs are only what the host knows: sighting exposure times and plate places, the believed
(commanded) pose series, the commanded path's acceleration, and the radius from the sightings
(control/ballgate.py; here a number). k is reported raw; physical consistency (Wensing, Kim &
Slotine, arXiv:1701.04395) enters only as the landmarks the card's words are allowed in
(evals/ballid.py `classify`).
"""

from __future__ import annotations

import math

import numpy as np
from numpy.typing import NDArray
from scipy.signal import butter, csd, filtfilt

from core.units import G_MM

DT = 1.0 / 120.0  # s: the working grid (the camera's frame rate, hw/camera.py ball_stream)
FC = 6.0  # Hz: the sightings' low-pass for the acceleration chain (above the excitation, below noise)
HEAVY_FC = 10.0  # Hz: low-pass for the velocity that integrates the rolling (the 6 Hz chain cuts the
# path's corners and shortens the rolled distance by percent - phase drift for the heavy basis)
EDGE = 0.75  # s dropped at each end (filter edge, the path's ramps)
VMIN = 20.0  # mm/s: below it the ball may be held by friction; the model does not apply there
ANG_MAX = 3 * math.pi  # rad of rolling per heavy-side chunk at most (1.5 revolutions; see _chunks)
CHUNK_S = 15.0  # s per heavy-side chunk at most (the rolling restart; shorter chunks throw away the phase
# coherence that tells the offset from the tilt, longer ones let a radius error's drift build)
BIN_MM = 100.0  # mm of way per error cluster (the relief is correlated over a few mm; the heavy
# basis's own phase error is correlated over metres - 100 mm spans both without starving the meat)
LEADS = np.arange(0.0, 0.351, 0.01)  # s: feedforward lead grid (u against the reference)
DELAY_MAX = 0.12  # s: the relative delay (sighting clock against tilt clock) is searched within +-this
ZSHIFTS = (-0.06, 0.0, 0.06)  # s: extra instrument copies (the shaper's phase lead varies with frequency)


def tilt_accel(pose: NDArray[np.float64]) -> NDArray[np.float64]:
    """(m, 2) mm/s^2: tangential gravity of believed poses (x, y, z mm, roll, pitch, yaw deg)."""
    roll, pitch = pose[:, 3] * np.pi / 180, pose[:, 4] * np.pi / 180
    return np.column_stack([G_MM * np.sin(pitch), -G_MM * np.cos(pitch) * np.sin(roll)])


def _heavy_regs(v: NDArray[np.float64], radius_mm: float, chunk: NDArray[np.int64]) -> NDArray[np.float64]:
    """(n, 2, 6): (g/r) * P R(t) for velocity rows v (mm/s), R restarted per chunk, plus the
    phase-lag quadrature columns angle-since-restart * (g/r) * P R [a_ball x] (a_ball the rolling
    axis in the ball frame - the first-order shape of a radius error's phase lag, lag = err*angle,
    with its own coefficient vector beside delta's).

    R carries a ball-fixed vector round as the ball rolls: delta' = omega x delta,
    omega = (n x v)/r with n the plate normal (z in the plate frame; the tilt is a few degrees).
    """
    n = len(v)
    out = np.zeros((n, 2, 6))
    rot = np.eye(3)
    ang = 0.0
    for i in range(n):
        if i == 0 or chunk[i] != chunk[i - 1]:
            rot = np.eye(3)
            ang = 0.0
        out[i, :, :3] = (G_MM / radius_mm) * rot[:2]
        vv = v[i]
        sp = math.hypot(vv[0], vv[1])
        if sp > 1e-9:
            ax = np.array([-vv[1], vv[0], 0.0]) / sp
            th = sp * DT / radius_mm
            ab = rot.T @ ax
            sk = np.array([[0.0, -ab[2], ab[1]], [ab[2], 0.0, -ab[0]], [-ab[1], ab[0], 0.0]])
            out[i, :, 3:] = ang * (G_MM / radius_mm) * (rot @ sk)[:2]
            ang += th
            kx = np.array([[0.0, -ax[2], ax[1]], [ax[2], 0.0, -ax[0]], [-ax[1], ax[0], 0.0]])
            rot = (np.eye(3) + math.sin(th) * kx + (1 - math.cos(th)) * (kx @ kx)) @ rot
    return out


def _stack(tt, u, zcols, v, heavy, ch, nch):
    """Stacked (X, Z) over (sample, axis): X = [u, level(2), drag_c, drag_q, heavy(6/chunk)].

    Z instruments u by the reference and its shifted copies (the shaper's phase lead varies with
    frequency); level, drag and heavy are their own instruments.
    """
    sp = np.hypot(v[:, 0], v[:, 1])
    vh = v / np.sqrt(sp[:, None] ** 2 + 15.0**2)
    n = len(tt)
    nc = heavy.shape[2]
    p = 5 + nc * nch
    zoff = 2 * len(ZSHIFTS)
    X = np.zeros((2 * n, p))
    Z = np.zeros((2 * n, zoff + 4 + nc * nch))
    rows = np.arange(n)
    for ax in (0, 1):
        sl = slice(ax * n, (ax + 1) * n)
        X[sl, 0] = u[:, ax]
        X[sl, 1 + ax] = 1.0
        X[sl, 3] = -vh[:, ax]
        X[sl, 4] = -sp * v[:, ax]
        for j in range(len(ZSHIFTS)):
            Z[sl, 2 * j + ax] = zcols[j][:, ax]
        Z[sl, zoff + ax] = 1.0
        Z[sl, zoff + 2] = -vh[:, ax]
        Z[sl, zoff + 3] = -sp * v[:, ax]
        for j in range(nc):
            idx = 5 + ch * nc + j
            X[sl.start + rows, idx] = heavy[:, ax, j]
            Z[sl.start + rows, zoff + 4 + idx - 5] = heavy[:, ax, j]
    return X, Z


def _solve(X, Z, y):
    """2SLS: (beta, bread, map) with map = (Z'Z)^-1 Z'X, bread the bread of the sandwich."""
    ztzi = np.linalg.pinv(Z.T @ Z)
    a = Z.T @ X
    bread = np.linalg.pinv(a.T @ ztzi @ a)
    beta = bread @ (a.T @ ztzi @ (Z.T @ y))
    return beta, bread, ztzi @ a


def _grid(t_sight, xy, dur):
    """The sightings on the working grid: (tau, places, in-a-long-gap)."""
    tau = np.arange(0.0, dur, DT)
    ok = np.isfinite(xy).all(axis=1) & (t_sight >= -0.25) & (t_sight <= dur + 0.25)
    ts, ps = t_sight[ok], np.asarray(xy, float)[ok]
    order = np.argsort(ts)
    ts, ps = ts[order], ps[order]
    if len(ts) < 240:
        raise ValueError(f"ballid: {float(dur):g} s holds {len(ts)} sightings: too little to identify")
    p = np.column_stack([np.interp(tau, ts, ps[:, 0]), np.interp(tau, ts, ps[:, 1])])
    gi = np.clip(np.searchsorted(ts, tau), 1, len(ts) - 1)
    gap = (ts[gi] - ts[gi - 1]) > 0.25  # inside a long sighting gap: not interpolated over
    return tau, p, gap


def _chains(p):
    """(velocity, acceleration, rolling velocity) from grid places: the 6 Hz chain for the fit,
    the 10 Hz chain for the rolling (its corner-cutting shortens the rolled distance by percent)."""
    b, a = butter(4, FC, fs=1 / DT)
    vel = np.gradient(filtfilt(b, a, p, axis=0), DT, axis=0)
    acc = np.gradient(vel, DT, axis=0)
    bh, ah = butter(4, HEAVY_FC, fs=1 / DT)
    vel_h = np.gradient(filtfilt(bh, ah, p, axis=0), DT, axis=0)
    return vel, acc, vel_h


def _chunks(tau, vel_h, radius_mm, mask):
    """Chunk ids restarting the rolling basis: by time (CHUNK_S) and by rolled angle (ANG_MAX).

    The sighted distance carries a percent-level error (filter corner-cutting one way, sighting
    wiggle the other), and a chunk of N revolutions drifts N times that in phase. Measured on
    seeds 0-23 at the current programme: 1.5 revolutions per chunk (heavy balls' k rms at 60 s
    0.027) against four revolutions (0.105) - the phase drift, not the parameter count, is what
    the tail pays for. Chunks the mask leaves
    nearly empty (an edge, a slow stretch) merge into their predecessor, so ids are contiguous
    over the kept rows.
    """
    ang = np.cumsum(np.hypot(vel_h[:, 0], vel_h[:, 1])) * DT / float(radius_mm)
    chunk = np.zeros(len(tau), int)
    start, cid = 0, 0
    for i in range(1, len(tau)):
        if ang[i] - ang[start] > ANG_MAX or tau[i] - tau[start] > CHUNK_S:
            cid += 1
            start = i
        chunk[i] = cid
    counts = np.bincount(chunk[mask], minlength=int(chunk.max()) + 1)
    remap, nxt, merged = {}, 0, chunk.copy()
    for c in range(len(counts)):
        if counts[c] >= 120 or nxt == 0:
            remap[c], nxt = nxt, nxt + 1
        else:
            remap[c] = nxt - 1
    for c, nc in remap.items():
        merged[chunk == c] = nc
    return merged


def _lead(tt, uu, ref_accel):
    """The feedforward lead (s): the shift of the reference maximising its correlation with the
    believed tilt - the host's own series alone, no ball involved."""
    lead, best = 0.0, -np.inf
    for cand in LEADS:
        zz = ref_accel(tt + float(cand))
        den = math.sqrt(float((uu**2).sum() * (zz**2).sum()))
        c = float((uu * zz).sum()) / den if den > 0 else -np.inf
        if c > best:
            lead, best = float(cand), c
    return lead


def _delay(tau, acc, vel, heavy, chunk, tt, v_m, h_m, c_m, nch, y, zbase, u_of, ref_accel, lead):
    """The sighting-clock against tilt-clock delay (s), from the spectral IV ratio's phase.

    H(f) = S(a_clean, z)/S(u, z) = alpha * exp(-i*omega*tau): its magnitude is delay-free and its
    phase slope is the delay. (A projected-residual search over the delay cannot see it: with the
    reference as instrument, alpha simply rescales to absorb a wrong delay - measured bias +0.03
    in k at the objective's minimum on simulator logs.) a_clean is the ball's acceleration with
    the nuisance part (level, drag, heavy) taken out by an OLS fit at the current delay; two
    rounds.
    """
    delay = 0.0
    sp_all = np.hypot(vel[:, 0], vel[:, 1])
    vh_all = vel / np.sqrt(sp_all[:, None] ** 2 + 15.0**2)
    for _ in range(2):
        X0, _ = _stack(tt, u_of(tt - delay), zbase, v_m, h_m, c_m, nch)
        beta0, *_ = np.linalg.lstsq(X0, y, rcond=None)
        nuis = np.zeros((len(tau), 2))
        for ax in (0, 1):
            b = beta0[5:].reshape(-1, heavy.shape[2])[chunk]  # per-sample heavy coefficients
            nuis[:, ax] = (
                beta0[1 + ax]
                - beta0[3] * vh_all[:, ax]
                - beta0[4] * sp_all * vel[:, ax]
                + np.einsum("nj,nj->n", heavy[:, ax, :], b)
            )
        a_clean = acc - nuis
        u_grid = u_of(tau)
        z_grid = ref_accel(tau + lead)
        num = den = 0.0
        nperseg = int(min(1024, len(tau)))
        for ax in (0, 1):
            f_az, s_az = csd(a_clean[:, ax], z_grid[:, ax], fs=1 / DT, nperseg=nperseg)
            _, s_uz = csd(u_grid[:, ax], z_grid[:, ax], fs=1 / DT, nperseg=nperseg)
            band = (f_az >= 0.15) & (f_az <= 3.0) & (np.abs(s_uz) > 0)
            if not band.any():
                continue
            h = s_az[band] / s_uz[band]
            w = np.abs(s_az[band]) * np.abs(s_uz[band])
            om = 2 * np.pi * f_az[band]
            num += float((w * om * np.angle(h)).sum())
            den += float((w * om**2).sum())
        if den > 0:
            delay = float(np.clip(-num / den, -DELAY_MAX, DELAY_MAX))
    return delay


def _covariance(X, Z, y, beta, bread, zmap, bins, ntt):
    """The cluster sandwich: meat summed over (axis, way-bin) clusters of metres rolled."""
    resid = y - X @ beta
    meat = np.zeros((X.shape[1], X.shape[1]))
    for ax in (0, 1):
        rb = resid[ax * ntt : (ax + 1) * ntt]
        Zb = Z[ax * ntt : (ax + 1) * ntt]
        for bb in np.unique(bins):
            sel = bins == bb
            s = zmap.T @ (Zb[sel].T @ rb[sel])
            meat += np.outer(s, s)
    return bread @ meat @ bread


# An uneven skin pulls the ball the same way each time it lies on the same place, as a heavy side does, and the
# rows' own scatter does not see it: a tennis ball with no heavy side reads as 0.31 mm, 5.1 (rms) times the error
# of the rows (24 simulated machines); the same ball smooth reads as 0.04 mm, at most 0.07.
SKIN = 5.0
OFFSET_SE_MIN = 0.04  # mm


def _offset_read(beta, cov, alpha, nc, nch):
    """(|delta| mm, its standard error): per-chunk |beta|^2 noise-corrected, combined over chunks;
    the error is SKIN times the larger of chunk scatter and the delta method on |beta|^2, at least
    OFFSET_SE_MIN."""
    d2, var_d2 = [], 0.0
    for c in range(nch):
        idx = [5 + c * nc + j for j in range(3)]
        bc = beta[idx]
        cc = cov[np.ix_(idx, idx)]
        d2.append(max(float(bc @ bc) - float(np.trace(cc)), 0.0) / alpha**2)
        var_d2 += 4.0 * float(bc @ cc @ bc)  # delta method on |beta|^2, chunk variances summed
    offs = [math.sqrt(x) for x in d2]
    offset = float(math.sqrt(float(np.mean(d2)))) if d2 else 0.0
    se_scatter = float(np.std(offs) / math.sqrt(len(offs))) if len(offs) > 1 else 0.0
    se_delta = math.sqrt(var_d2) / max(nch, 1) / alpha**2 / (2.0 * max(offset, 0.1))
    return offset, max(SKIN * float(max(se_scatter, se_delta)), OFFSET_SE_MIN)


def estimate(t_sight, xy, t_pose, pose, ref_accel, radius_mm, dur):
    """One trial read: {k, k_se, offset_mm, offset_se, drag_c, drag_q, level_deg, delay_s, lead_s, alpha}.

    t_sight, t_pose: s on the programme clock (0 at its start). xy: (n, 2) mm at t_sight (rows may be
    NaN: not seen). pose: (m, 6) believed poses at t_pose. ref_accel: tau array -> (n, 2) mm/s^2, the
    commanded path's acceleration. radius_mm from the sightings. dur: use [0, dur]. ValueError where
    the window holds too little rolling.
    """
    tau, p, gap = _grid(t_sight, xy, dur)
    u_all = tilt_accel(np.asarray(pose, float))

    def u_of(q):
        return np.column_stack([np.interp(q, t_pose, u_all[:, 0]), np.interp(q, t_pose, u_all[:, 1])])

    vel, acc, vel_h = _chains(p)
    sp = np.hypot(vel[:, 0], vel[:, 1])
    way = np.cumsum(sp) * DT
    mask = (tau >= EDGE) & (tau <= dur - EDGE) & (sp >= VMIN) & ~gap
    if mask.sum() < 240:
        raise ValueError(f"ballid: {float(dur):g} s holds {int(mask.sum())} rolling samples: too little motion")
    chunk = _chunks(tau, vel_h, radius_mm, mask)
    heavy = _heavy_regs(vel_h, float(radius_mm), chunk)
    tt = tau[mask]
    v_m, h_m, c_m = vel[mask], heavy[mask], chunk[mask]
    nch = int(c_m.max()) + 1
    y = np.concatenate([acc[mask, 0], acc[mask, 1]])
    lead = _lead(tt, u_of(tt), ref_accel)
    zbase = [ref_accel(tt + lead + s) for s in ZSHIFTS]
    delay = _delay(tau, acc, vel, heavy, chunk, tt, v_m, h_m, c_m, nch, y, zbase, u_of, ref_accel, lead)
    X, Z = _stack(tt, u_of(tt - delay), zbase, v_m, h_m, c_m, nch)
    beta, bread, zmap = _solve(X, Z, y)
    bins = (way[mask] // BIN_MM).astype(int)
    cov = _covariance(X, Z, y, beta, bread, zmap, bins, len(tt))
    alpha = float(beta[0])
    se_alpha = math.sqrt(max(float(cov[0, 0]), 0.0))
    if alpha <= 0.05:
        raise ValueError(f"ballid: alpha {alpha:g} is not a rolling ball's (1/(1+k) from 0.5 to 0.75)")
    offset, offset_se = _offset_read(beta, cov, alpha, heavy.shape[2], nch)
    # The sandwich sees the residuals, not the basis's own phase error: a wrong rolled distance
    # (percent-level, from the sightings' smoothing) leaves a heavy-pull residue of order
    # (offset/radius) * phase-error that no row-residual binning counts, and the sandwich itself
    # runs optimistic at 1.5-revolution chunks. Both parts are calibrated on seeds 0-99 at the
    # current programme: with 1.6x the sandwich and (0.85 * offset/radius)^2 the coverage at
    # 60 s is 0.78 within 1 sigma, 0.94 within 2 (evals/ballid.py --study rows):
    k_se = math.sqrt((1.6 * se_alpha / alpha**2) ** 2 + (0.85 * offset / float(radius_mm)) ** 2)
    return {
        "k": float(1.0 / alpha - 1.0),
        "k_se": float(k_se),
        "alpha": alpha,
        "alpha_se": se_alpha,
        "offset_mm": offset,
        "offset_se": offset_se,
        "drag_c": float(beta[3]),
        "drag_q": float(beta[4]),
        "level_deg": np.degrees(np.arcsin(np.clip(beta[1:3] / alpha / G_MM, -1, 1))),
        "delay_s": delay,
        "lead_s": lead,
    }
