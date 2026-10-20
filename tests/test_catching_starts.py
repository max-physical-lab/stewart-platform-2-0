"""The planner's start enumeration and path cuts (catching/plan.py _starts, oracle.path_until, Path.packed) against
the code they replaced (5bc8dfb, frozen here), output for output."""

import copy

import numpy as np

from catching import plan as CP
from catching.oracle import A_PLAN, HOLD_STEP, STILL, path_until, within
from catching.traj import Path, Seg, ramp_time


def _starts_5bc8dfb(path, t_last, rest=None):
    """oracle.starts at 5bc8dfb."""
    yield path
    z, v, a = path.state
    if abs(v) < STILL and abs(a) < STILL:
        rest = path
    else:
        if rest is None or rest.t <= path.t:
            rest = copy.deepcopy(path)
            Tb = max(ramp_time(v, A_PLAN), 0.02)
            rest.to(rest.t + Tb, (z + v * Tb / 2, 0, 0))
        if not within(rest, path.t):
            return
        yield rest
    for t0 in np.arange(rest.t + HOLD_STEP, t_last, HOLD_STEP):
        yield copy.deepcopy(rest).cruise(t0)


def _plan_starts_5bc8dfb(path, t_last, rest, step):
    """plan._starts at 5bc8dfb (the look-ahead's: the rest's holds `step` apart)."""
    it = _starts_5bc8dfb(path, t_last, rest)
    yield next(it)
    if step == HOLD_STEP:
        yield from it
        return
    for p0 in it:
        yield p0
        r = p0
        break
    else:
        return
    for t0 in np.arange(r.t + step, t_last, step):
        yield copy.deepcopy(r).cruise(t0)


def _path_until_5bc8dfb(path, t):
    out = Path(path.segs[0].c[0], path.segs[0].t0)
    for s in path.segs:
        if s.t0 < t:
            out.segs.append(Seg(s.t0, min(s.t1, t), s.c))
    out.t = out.segs[-1].t1
    out.state = tuple(path.at(out.t, d) for d in range(3))
    if out.t < t:
        out.cruise(t)
    return out


def _key(p: Path):
    return [(s.t0, s.t1, s.c.tobytes()) for s in p.segs], tuple(map(float, p.state)), float(p.t)


def _paths(n, seed):
    """Plans as the host makes them: a few segments, ending moving or at rest (exactly, or a cut's ~1e-13)."""
    rng = np.random.default_rng(seed)
    for _ in range(n):
        p = Path(rng.uniform(0, 80), rng.uniform(0, 2))
        for _ in range(rng.integers(1, 6)):
            p.to(p.t + rng.uniform(0.02, 0.2), (rng.uniform(-10, 85), rng.uniform(-500, 500), rng.uniform(-2e4, 2e4)))
        end = rng.integers(3)
        if end:  # to rest (1: and held)
            p.to(p.t + rng.uniform(0.05, 0.2), (rng.uniform(0, 80), 0, 0))
            if end == 2:
                p.cruise(p.t + rng.uniform(0.05, 0.5))
        yield p, rng


def test_starts_are_the_generators_they_replaced():
    kinds = set()
    for p, rng in _paths(300, seed=1):
        cut = path_until(p, rng.uniform(p.segs[0].t0 + 0.01, p.t + 0.1))
        rest = [None, p, path_until(p, cut.t - 0.005)][rng.integers(3)]
        t_last = cut.t + rng.uniform(0.0, 0.8)
        for step in (HOLD_STEP, CP.LOOK_STEP):
            first, r, times = CP._starts(cut, t_last, rest, step)
            got = first + ([] if r is None else [copy.deepcopy(r).cruise(t0) for t0 in times])  # no rest: no holds
            want = list(_plan_starts_5bc8dfb(cut, t_last, rest, step))
            assert [_key(x) for x in got] == [_key(x) for x in want]
            kinds.add((step, len(first), r is None, abs(cut.state[1]) < STILL))
    assert len(kinds) >= 6  # moving and at rest, a rest that brakes and one that breaks a limit, both steps


def test_path_until_and_packed_are_the_linear_ones():
    for p, rng in _paths(300, seed=2):
        for t in np.concatenate([rng.uniform(p.segs[0].t0, p.t + 0.2, 6), [s.t1 for s in p.segs], [s.t0 for s in p.segs[1:]]]):
            if t <= p.segs[0].t0:
                continue
            assert _key(path_until(p, t)) == _key(_path_until_5bc8dfb(p, t))
            s0, s1, C = p.packed(t)
            keep = [s for s in p.segs if s.t1 >= t]
            assert s0.tolist() == [s.t0 for s in keep] and s1.tolist() == [s.t1 for s in keep]
            assert C.tobytes() == np.array([s.c for s in keep]).reshape(-1, 6).tobytes()
