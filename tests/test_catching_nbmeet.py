"""The compiled planner checks (catching/nbmeet.py, nbpath.py) against the numpy code they replaced (class b, tests/floatcmp.py): bit for bit where np.interp's bits are the
compiled one's (this Mac: arm64 numpy fuses interp's multiply-add, mirrors_accelerate()), elsewhere within a few ulp
(NEAR relative: an unfused multiply-add differs by 1 ulp, and the candidates' end speeds are a short sum of such values)."""

from typing import Any

import numpy as np
import pytest

from balance.ball import BALLS
from catching import nbmeet
from catching import plan as CP
from catching.machine import heave_cap, heave_table, z_range
from catching.oracle import A_HOLD, A_PLAN, A_TRACK, U_GRID, WINDOW, within
from catching.traj import G_MM, Path, quintics
from tests.floatcmp import EPS, same

NEAR = 1e-12


A_MEET = A_TRACK  # the bit-for-bit pass's bound: the arithmetic is the same at any; at Catch's A_PLAN = A_TRACK/2 none of
# the dock sample's 400 hops is feasible, and the pass is to compare feasible candidates too

def _meet_numpy(t_s, start, t, zb, vb, fracs=None, lead=0.0, ease_a=None):
    """plan._meet before it was compiled (5bc8dfb), full rows; with the z ceiling (A56) beside its floor."""
    Z_MIN, Z_MAX = z_range()
    k = np.flatnonzero((t >= t_s + CP.T_MIN + lead - 1e-9) & (t <= t_s + CP.T_MAX + lead + 1e-9) & (vb <= 0))
    if not k.size:
        return k, None, None, None
    dock = fracs is None
    F = 1 if dock else len(fracs)
    zk, vk, tk = zb[k], vb[k], t[k]
    v1 = np.broadcast_to(vk, (F, k.size)) if dock else -np.asarray(fracs)[:, None] * heave_cap(zk)[None, :]
    a1 = np.full((F, k.size), -G_MM if dock else 0.0)
    z1 = zk[None, :] - v1 * lead
    T = np.broadcast_to(tk - lead - t_s, (F, k.size))
    c = quintics(T, start, (z1, v1, a1))
    tau = T[..., None] * np.linspace(0, 1, CP.SAMPLES)
    cc = c[..., None, :]
    z = cc[..., 5]
    for j in (4, 3, 2, 1, 0):
        z = z * tau + cc[..., j]
    v = (((5 * cc[..., 5] * tau + 4 * cc[..., 4]) * tau + 3 * cc[..., 3]) * tau + 2 * cc[..., 2]) * tau + cc[..., 1]
    acc = ((20 * cc[..., 5] * tau + 12 * cc[..., 4]) * tau + 6 * cc[..., 3]) * tau + 2 * cc[..., 2]
    zt, vt = np.interp(t_s + tau, t, zb), np.interp(t_s + tau, t, vb)
    below = (zt - z >= np.where(v > 0, (v - vt) * CP.STRIKE_T, 0.0) - 1e-6).all(-1)
    peak = np.abs(acc).max(-1)
    ok = (below & (np.abs(v) <= heave_cap(z)).all(-1) & (peak <= A_MEET) & (z.min(-1) >= Z_MIN)
          & (z.max(-1) <= Z_MAX) & (z1 >= Z_MIN) & (z1 <= Z_MAX) & (np.abs(v1) <= heave_cap(z1)))
    if dock and ease_a is not None:
        ok &= z1 - np.abs(v1) * (1.875 * np.abs(v1) / ease_a + 0.02) / 2 >= Z_MIN
    if not dock:
        s2 = np.linspace(0, 1, 9) * lead
        zc = z1[..., None] + v1[..., None] * s2
        ok &= ((zk >= Z_MIN) & (np.abs(v1) <= heave_cap(zk)) & (vk < v1)
               & (np.interp(tk[:, None] - lead + s2, t, zb)[None] - zc >= -1e-6).all(-1))
    return k, ok, v1, peak


def _compiled(t_s, start, t, zb, vb, fracs=None, lead=0.0, ease_a=None, first=False):
    dock = fracs is None
    z0, v0, a0 = (float(x) for x in start)
    return nbmeet.meet(float(t_s), z0, v0, a0, t, zb, vb, np.empty(0) if dock else np.asarray(fracs, float),
                       dock, float(lead), np.nan if ease_a is None else float(ease_a), CP._LIN,
                       CP._LIN9 * lead, *heave_table(), CP.T_MIN, CP.T_MAX, A_MEET, *z_range(), CP.STRIKE_T, G_MM, first)


def _flights(n, seed=0, slow=False):
    """slow: hops a dock can meet (|v| ≤ V(z) ≈ 0.6–1 m/s at the plate), else falls and throws."""
    rng = np.random.default_rng(seed)
    for _ in range(n):
        moving = rng.random() < 0.4  # else at rest (the most common start)
        start = (rng.uniform(-10, 60), rng.uniform(-400, 400) * moving, rng.uniform(-1e4, 1e4) * moving)
        z0, v0 = (rng.uniform(5, 80), rng.uniform(-500, 1200)) if slow else (rng.uniform(60, 900), rng.uniform(-3000, 2000))
        t, zb, vb = CP.flight(start[0] + z0, v0, BALLS["golf"], 0.0)  # (the ball's bottom above the plate)
        yield rng.uniform(-0.02, 0.15), start, t, zb, vb


@pytest.mark.parametrize("kind", ["dock", "touch"])
def test_meet_is_the_numpy_pass_bit_for_bit(kind):
    n_ok = 0
    for t_s, start, t, zb, vb in _flights(400 if kind == "dock" else 60, seed={"dock": 1, "touch": 2}[kind], slow=kind == "dock"):
        kw: dict[str, Any] = {"ease_a": A_HOLD} if kind == "dock" else {"fracs": U_GRID, "lead": WINDOW / 2}
        k0, ok0, v10, pk0 = _meet_numpy(t_s, start, t, zb, vb, **kw)
        k, ok, v1, pk = _compiled(t_s, start, t, zb, vb, **kw)
        assert np.array_equal(k, k0)
        if ok0 is None:
            continue
        assert v10 is not None and pk0 is not None  # (a meet with its ok has both)
        ok0 = np.atleast_2d(ok0)
        assert np.array_equal(ok, ok0)
        v10 = np.ascontiguousarray(np.atleast_2d(v10))
        same(v1, v10, NEAR * (1 + np.abs(v10)), "v1")
        pk0 = np.atleast_2d(pk0)
        same(pk[ok], pk0[ok0], NEAR * (1 + np.abs(pk0[ok0])), "pk")
        assert np.isnan(pk[~ok]).all()
        n_ok += int(ok.sum())
        if kind == "touch":  # first: each speed up to its earliest ok contact
            _, okf, v1f, pkf = _compiled(t_s, start, t, zb, vb, first=True, **kw)
            assert np.isnan(pkf[~okf]).all()  # what first skipped reads NaN (end v too, past each row's hit)
            for f in range(len(U_GRID)):
                hit = np.flatnonzero(okf[f])
                if hit.size:
                    assert np.isnan(v1f[f, hit[0] + 1:]).all() and not np.isnan(v1f[f, :hit[0] + 1]).any()
            for f in range(len(U_GRID)):
                hit = np.flatnonzero(ok0[f])
                assert np.flatnonzero(okf[f]).tolist() == hit[:1].tolist()
    assert n_ok > 50  # the sample has feasible candidates, not only refusals


def test_interp_is_numpys_at_every_branch():
    rng = np.random.default_rng(3)
    xp = np.arange(0.0, 2.0, 1e-3) + 0.37
    fp = rng.normal(size=xp.size).cumsum()
    x = np.concatenate([rng.uniform(xp[0] - 0.1, xp[-1] + 0.1, 5000), xp[::7], [xp[0], xp[-1], np.nan, np.inf, -np.inf]])
    got = np.array([nbmeet.interp(v, xp, fp, -7.0, 9.0) for v in x])
    ref = np.interp(x, xp, fp, left=-7.0, right=9.0)
    same(got, ref, 4 * EPS * (1 + np.abs(ref)), "interp")
    zg, vg = heave_table()
    z = rng.uniform(zg[0] - 5, zg[-1] + 5, 3000)
    ref = heave_cap(z)
    same(np.array([nbmeet.interp(v, zg, vg, 0.0, 0.0) for v in z]), ref, 4 * EPS * (1 + np.abs(ref)), "heave_cap")


def _span_numpy(path, t0, dt=1e-3):
    t = np.arange(t0, path.t + dt / 2, dt)
    out, todo = np.empty((3, len(t))), np.ones(len(t), bool)
    for s in path.segs:
        m = todo & (t <= s.t1)
        if m.any():
            out[:, m] = [s.at(t[m], d) for d in range(3)]
            todo &= ~m
    z, v, _ = path.state
    out[:, todo] = [z + v * (t[todo] - path.t), np.full(todo.sum(), v), np.zeros(todo.sum())]
    return t, out


def _paths(n, seed=0):
    rng = np.random.default_rng(seed)
    for _ in range(n):
        p = Path(rng.uniform(0, 80), rng.uniform(0, 2))
        for _ in range(rng.integers(1, 12)):
            p.to(p.t + rng.uniform(0.005, 0.2), (rng.uniform(-20, 90), rng.uniform(-900, 900), rng.uniform(-3e4, 3e4)))
        if rng.random() < 0.5:
            p.cruise(p.t + rng.uniform(0.01, 0.3))
        yield p, rng.uniform(p.segs[0].t0 - 0.05, p.t + 0.05)


def test_span_and_within_are_the_numpy_ones():
    passed = 0
    for p, t0 in _paths(300):
        t, out = p.span(t0)
        t_ref, ref = _span_numpy(p, t0)
        assert t.tobytes() == t_ref.tobytes() and out.tobytes() == ref.tobytes()
        z, v, a = ref
        Z_MIN, Z_MAX = z_range()
        want = bool((z >= Z_MIN).all() and (z <= Z_MAX).all() and (np.abs(v) <= 1.01 * heave_cap(z) + 1).all() and (np.abs(a) <= 1.01 * A_PLAN).all())
        assert within(p, t0) == want
        passed += want
    assert 10 < passed < 290  # both answers are exercised


def test_path_reads_are_the_linear_scans():
    for p, _t0 in _paths(100, seed=5):
        for t in np.concatenate([np.linspace(p.segs[0].t0 - 0.1, p.t + 0.1, 50), [s.t1 for s in p.segs], [s.t0 for s in p.segs]]):
            for d in range(3):
                seg = next((s for s in p.segs if t <= s.t1), None)
                if t <= p.segs[0].t0:
                    want = p.segs[0].at(p.segs[0].t0, d)
                elif seg is not None:
                    want = seg.at(t, d)
                else:
                    z, v, _ = p.state
                    want = z + v * (t - p.t) if d == 0 else v if d == 1 else 0.0
                assert p.at(t, d) == want


def test_scan_is_meet_at_the_first_start_with_an_ok_candidate():
    for kind in ("dock", "touch"):
        for t_s, start, t, zb, vb in _flights(40, seed={"dock": 3, "touch": 4}[kind], slow=kind == "dock"):
            dock = kind == "dock"
            fr = np.empty(0) if dock else np.asarray(U_GRID, float)
            lead = 0.0 if dock else WINDOW / 2
            n = 6
            ts = t_s + 0.02 * np.arange(n)
            zs, vs, accs = (np.full(n, float(x)) for x in start)
            args = (t, zb, vb, fr, dock, lead, A_HOLD if dock else np.nan, CP._LIN, CP._LIN9 * lead, *heave_table(),
                    CP.T_MIN, CP.T_MAX, A_PLAN, *z_range(), CP.STRIKE_T, G_MM, not dock)
            for j0 in (0, 2):
                want = next(((j, r) for j in range(j0, n) for r in [nbmeet.meet(ts[j], zs[j], vs[j], accs[j], *args)]
                             if r[1].any()), None)
                j, k, ok, v1, pk = nbmeet.scan(ts, zs, vs, accs, j0, *args)
                if want is None:
                    assert j == -1 and not k.size
                    continue
                assert j == want[0] and np.array_equal(k, want[1][0]) and np.array_equal(ok, want[1][1])
                assert v1.tobytes() == want[1][2].tobytes() and pk.tobytes() == want[1][3].tobytes()
