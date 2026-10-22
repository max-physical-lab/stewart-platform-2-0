"""balance/ctlkernel.py step and tilt_pose in torch (batched, both axes): the Balancer's reaction to the ball, so the
hybrid's gradient sees the LQR the residual rides on. Same operations; the branch conditions (the integral's band and
dwell, the guard's closing test) are taken on the values and pass no gradient, as the kernel's."""

from __future__ import annotations

import math

import torch as th

from balance.ctlkernel import G_MM

DEG = math.pi / 180


def _norm(v: th.Tensor) -> th.Tensor:
    return v.pow(2).sum(-1, keepdim=True).clamp_min(1e-24).sqrt()


def clipnorm(v: th.Tensor, cap: th.Tensor) -> th.Tensor:
    n = _norm(v)
    return th.where(n <= cap, v, v * cap / n)


def step(K, r, pos, vel, bias, a, ie, w, hold, dt: float, k, ctl):
    """K (B, 4); r (2,); pos, vel, bias, a, ie, w (B, 2); hold (B, 1); k (B, 1); ctl (B, 11) rl/residual.py ctl_row.
    Returns (a, ie, w, hold) after dt."""
    a_cap, w_cap, i_band, i_speed, i_dwell, guard, allow, lift, s_min = (ctl[:, i:i + 1] for i in range(9))
    e = pos - r
    capped = _norm(a) >= a_cap * 0.999
    band = (_norm(e) < i_band) & (_norm(vel) < i_speed) & ~capped
    open_s = th.where(band, hold + dt, th.zeros_like(hold))
    ie = th.where(band & (open_s >= i_dwell), ie + e * dt, ie)
    z = a + bias
    wv = -(K[:, 0:1] * ie + K[:, 1:2] * e + K[:, 2:3] * vel + K[:, 3:4] * z)
    n = _norm(e)
    u = e / n
    vc = -(vel * u).sum(-1, keepdim=True)
    b = guard * a_cap
    t_r = (b - (z * u).sum(-1, keepdim=True)).clamp_min(0.0) / w_cap
    short = vc * vc / (2 * b) + vc * t_r / 2 - (n + allow)
    m = (w_cap * (short / 5.0).clamp(max=1.0) - (wv * u).sum(-1, keepdim=True)).clamp_min(0.0)
    on = (guard > 0) & (n >= 1e-9) & (vc > 0)
    wv = th.where(on, wv + m * u, wv)
    h = th.maximum(_norm(pos), s_min)
    dw = G_MM / (1 + k) * (lift * G_MM / h)
    wv = clipnorm(wv, w_cap)
    na = _norm(a)
    ua = a / na
    room = (a_cap - na).clamp_min(0.0)
    excess = (wv * ua).sum(-1, keepdim=True) - (2 * dw * room).clamp_min(1e-18).sqrt()
    wv = th.where((na > 0) & (excess > 0), wv - excess * ua, wv)
    w = w + clipnorm(wv - w, dw * dt)
    a = clipnorm(a + w * dt, a_cap)
    return a, ie, w, open_s


def tilt_pose(a, k, tilt_max, c) -> th.Tensor:
    """(B, 6) pose (mm, deg): the tilt for a, about the pivot c (3,)."""
    n = clipnorm(a * (1 + k) / G_MM, th.sin(tilt_max * DEG))
    p = th.asin(n[:, 0:1])
    rr = th.asin(-n[:, 1:2] / th.cos(p))
    sr, cr, sp, cp = th.sin(rr), th.cos(rr), th.sin(p), th.cos(p)
    R0 = th.cat([cp, sp * sr, sp * cr], 1)
    R1 = th.cat([th.zeros_like(cp), cr, -sr], 1)
    R2 = th.cat([-sp, cp * sr, cp * cr], 1)
    t = c - th.stack([(R0 * c).sum(1), (R1 * c).sum(1), (R2 * c).sum(1)], 1)
    return th.cat([t, rr / DEG, p / DEG, th.zeros_like(p)], 1)
