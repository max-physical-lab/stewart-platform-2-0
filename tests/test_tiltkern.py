"""catching/tiltkern.py (the compiled envelope g) is the array construction it replaced, and the plans read it
(tiltcap.within): a tilt the caps allow but g does not is refused; the glide's levels keep to g toward any push."""

import math
from types import SimpleNamespace

import numpy as np

from catching import glidecert, tiltcap
from catching.tiltcap import REACH, SLOPE, SLOPE_PHI

RNG = np.random.default_rng(7)


def _gap(x, lo, hi):
    return np.maximum(np.maximum(lo - x, x - hi), 0.0)


def _reference(poses, slope=SLOPE, slope_phi=SLOPE_PHI):
    """g as the array code wrote it: every cell of the window, every pose, the three sectors (the test's oracle)."""
    T = tiltcap._table()
    P = np.atleast_2d(np.asarray(poses, float))
    zs, ds, M, S = T["z"], T["d"], T["M"], T["S"]
    nz, na, nd = len(zs), len(T["az"]), len(ds)
    step = float(T["az"][1] - T["az"][0])
    z, d = P[:, 2], np.hypot(P[:, 0], P[:, 1])
    az = np.degrees(np.arctan2(P[:, 1], P[:, 0])) % 360.0
    phi = tiltcap.lean(P)[1]
    reach = REACH / slope
    nzw, ndw = math.ceil(reach / float(np.diff(zs).min())) + 1, math.ceil(reach / float(np.diff(ds).min())) + 1
    nw = na // 2
    iz = np.clip(np.searchsorted(zs, z) - 1, 0, nz - 2)[:, None] + np.arange(-nzw, nzw + 1)
    kd = np.clip(np.searchsorted(ds, d, side="right") - 1, 0, nd - 2)[:, None] + np.arange(-ndw, ndw + 1)
    jw = (np.floor(az / step).astype(int)[:, None] + np.arange(-nw, nw + 1)) % na
    ok_z, ok_k = (iz >= 0) & (iz <= nz - 2), (kd >= 0) & (kd <= nd - 2)
    iz, kd = np.clip(iz, 0, nz - 2), np.clip(kd, 0, nd - 2)
    gz, gd = _gap(z[:, None], zs[iz], zs[iz + 1]), _gap(d[:, None], ds[kd], ds[kd + 1])
    off = (az[:, None] - jw * step) % 360.0
    delta = np.where(off <= step, 0.0, np.minimum(off - step, 360.0 - off))
    gaz = np.where(delta < 90.0, d[:, None] * np.sin(np.radians(delta)), d[:, None])
    dist = np.hypot(gz[:, :, None, None], np.maximum(gd[:, None, None, :], gaz[:, None, :, None]))
    w = 2 * math.pi / S
    s0 = np.floor(phi / w).astype(int)
    ss = (s0[:, None] + np.arange(-1, 2)) % S
    off_s = np.degrees(phi[:, None] - (s0[:, None] + np.arange(-1, 2)) * w)
    dphi = np.where((off_s >= 0) & (off_s <= np.degrees(w)), 0.0, np.minimum(np.abs(off_s), np.abs(off_s - np.degrees(w))))
    m = M[iz[:, :, None, None, None], jw[:, None, :, None, None], kd[:, None, None, :, None], ss[:, None, None, None, :]]
    valid = ok_z[:, :, None, None, None] & ok_k[:, None, None, :, None]
    g = np.where(valid, m + slope * dist[..., None] + slope_phi * dphi[:, None, None, None, :], np.inf)
    out = np.minimum(g.reshape(len(P), -1).min(axis=1), REACH)
    edge = np.minimum(np.minimum(z - zs[0], zs[-1] - z), ds[-1] - d)
    return np.where(edge > 0, np.minimum(out, slope * edge), 0.0)


def _poses(n):
    T = tiltcap._table()
    P = np.column_stack([RNG.uniform(-150, 150, n), RNG.uniform(-150, 150, n), RNG.uniform(-20, 90, n),
                         RNG.uniform(-8, 8, n), RNG.uniform(-8, 8, n), np.zeros(n)])
    P[: n // 5, :2] *= 0.05  # near the centre line (every azimuth cell within reach)
    P[n // 5: n // 3, 2] = RNG.choice(T["z"], n // 3 - n // 5)  # on the z nodes
    return P


def test_the_kernel_is_the_array_construction():
    P = _poses(400)
    assert np.allclose(tiltcap.envelope(P), _reference(P), atol=1e-12, rtol=0)
    assert np.allclose([tiltcap.smooth1(p) for p in P[:60]], tiltcap.envelope(P[:60]), atol=1e-12, rtol=0)


def test_toward_any_push_is_under_every_push_and_a_reach_only_cuts_it():
    P = _poses(300)
    g, many = tiltcap.envelope(P), tiltcap.envelope(P, many=True)
    assert (many <= g + 1e-12).all()
    for p, m in zip(P[:30], many[:30]):
        for push in range(0, 360, 45):
            q = p.copy()
            q[3], q[4] = -3.0 * math.sin(math.radians(push)), 3.0 * math.cos(math.radians(push))
            assert tiltcap.smooth1(q) >= m - 1e-9
    assert np.allclose(tiltcap.envelope(P, many=True, reach=3.0), np.minimum(many, 3.0), atol=1e-12)


def test_the_plans_read_g_a_tilt_the_caps_allow_and_g_does_not_is_refused(monkeypatch):
    """In a cell of 8° nodes and 1 mm from the next, whose far node is 0: the least of the brackets says 8°, g SLOPE°."""
    T = dict(tiltcap._table())
    k = 6
    cap = np.full_like(T["cap"], 8.0)
    cap[:, :, k + 2:, :] = 0.0
    T.update(cap=cap, any=cap.min(axis=3, keepdims=True), lists=(list(T["z"]), cap.tolist()), M=(M := tiltcap._cells(cap)),
             Many=M.min(axis=3, keepdims=True))
    monkeypatch.setattr(tiltcap, "_T", [tiltcap.assets()[1], T])
    pose = np.array([[float(T["d"][k + 1]) - 1.0, 0.0, 40.0, 0.0, 3.0, 0.0]])
    g = tiltcap.SLOPE * 1.0  # (1 mm from the 0 cell)
    assert tiltcap.caps(pose)[0] == 8.0 and tiltcap.smooth1(pose[0]) == g
    assert not tiltcap.within(pose * np.array([1, 1, 1, 0, (g + 1.0) / 3.0, 1]))  # g + 1° asked of a g
    assert tiltcap.within(pose * np.array([1, 1, 1, 0, (g - 0.5) / 3.0, 1]))  # g − 0.5°


def test_the_glides_levels_keep_to_g_toward_any_push():
    c = glidecert.GlideCert.__new__(glidecert.GlideCert)
    c.balance = SimpleNamespace(policy=SimpleNamespace(c=np.array([0.0, 0.0, 30.0])))
    n = 80
    base = np.column_stack([RNG.uniform(-90, 90, n), RNG.uniform(-90, 90, n), RNG.uniform(0, 70, n), np.zeros((n, 3))])
    lev = c._levels(base)
    assert ((lev == 0) | ((lev >= 1) & (lev <= 8) & (lev == np.round(lev)))).all() and lev.max() > 0
    ang = np.arange(glidecert.DISK) * 2 * math.pi / glidecert.DISK
    for b, level in zip(base, lev):
        if level:
            r = 30.0 * math.sin(math.radians(level))
            pts = np.vstack([b, *[b + [r * math.cos(a), r * math.sin(a), 0, 0, 0, 0] for a in ang]])
            assert tiltcap.envelope(pts, many=True).min() >= level - 1e-9
