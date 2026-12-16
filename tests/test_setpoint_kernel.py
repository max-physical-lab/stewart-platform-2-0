"""The stream filter's numba step (host/rules/setpoint_kernel.py) against the numpy it replaced, bit for bit:
the filter's x and v after every tick on real budgets (a sway, a jumping slider, a takeover past W that
brakes, a held target settling to still, a clock going back, a long gap), and the two reductions it writes
out by hand (numpy's BLAS: A·u and (y∘c)·Vᵀ) on random data of wide dynamic range. Class (b), tests/floatcmp.py:
the hand-written sums copy Accelerate's order, so where source.float_env.mirrors_accelerate() everything is
bit for bit; on another BLAS (OpenBLAS orders its sums differently) the primitives are within the forward-error
bound n·eps·Σ|terms| and each filter tick within TRAJ of numpy's from the SAME state (_run hands numpy's filter
the kernel's x and v before every tick: free-running, a one-ulp difference crosses a branch, the brake or a cap, and
the two trajectories part by 1e-2 within 100 ticks, measured on the AWS box). The brake threshold is 1 + kern.OVER_EPS, so
the clamp's ulp at the cap cannot pick a branch (issue #331): a tick is skipped only within NOISE of that threshold."""

import copy
import math
from typing import cast

import numpy as np
import pytest

from host.rules import setpoint_kernel as kern
from host.rules import streamband
from host.rules.dynamics import Dynamics
from host.rules.streambudget import Local, StreamBudget
from host.session.scenarios import SCENARIOS
from host.rules.setpoint import BRAKE_MIN, MAX_DT, REFRESH, SNAP, StreamFilter
from source.float_env import mirrors_accelerate
from tests.floatcmp import EPS, same
from tests.kernel_inputs import SP_AC, SP_C, SP_W, setpoint_run

RATE = 800
TRAJ = (
    1e-9  # relative, off Accelerate's order: 1e-9 of a state (mm, rad/s…) is ~7 orders above one ulp of sum-order noise
)
NOISE = 1e-14  # on `over`: ~8× the sum-order bound 5·2⁻⁵²·1.15 ≈ 1.3e-15 (kern.OVER_EPS's derivation); the band a tick may still flip in


def _cap(d, cap, s_max=1.0):
    with np.errstate(divide="ignore"):
        return float(min(s_max, np.min(np.where(d > 0, cap / d, np.inf))))


def _fit(M, u, cap, s_max=1.0):
    return _cap(np.abs(M @ u), cap, s_max)


class Numpy(StreamFilter):
    """host/rules/setpoint.py as it was before the kernel (numpy: `Local.peak`, `@`), its tick verbatim."""

    braked = 0

    def _refresh(self, t):
        still = not self.v.any() and np.array_equal(self.x, self.target)
        if self.local is not None and (t - self.since < REFRESH or still):
            return
        self.local = self.budget.at(self.x) or self.local
        if self.local is None:
            raise ValueError("no budget")
        self.since = t

    def at(self, t):
        real = 0.0 if self.last is None else max(0.0, t - self.last)
        dt = min(real, MAX_DT)
        self.last = t if self.last is None else max(self.last, t)
        n = max(
            1, math.ceil(dt * self.omega / streamband.H_MAX - 1e-9)
        )  # (the filter's substeps, setpoint.py at: each refreshes)
        for k in range(1, n + 1):
            self._aim(
                self.last - real + k * real / n, real / n
            )  # (the playback is the filter's, on the host's clock: setpoint.py at)
            self._refresh(self.last - dt + k * dt / n)
            self._tick(dt / n)
        if self.braking and not self.moving():
            self.braking = False
        return self.x.copy()

    def _tick(self, dt):
        assert self.local is not None
        J, room = self.local.J, self.local.room
        w_cap = np.full(6, self.budget.W)
        over = 1 / _fit(J, self.v, w_cap, np.inf)
        hot = over > 1 + kern.OVER_EPS  # (the kernel's predicate: at the cap within OVER_EPS is not over)
        if hot or self.braking:  # (braking = a target flipped behind the moving stream, StreamFilter.set)
            self.braked += 1
            excess = (over - 1) * self.budget.C if hot else 0.0
            left = np.maximum(BRAKE_MIN * room, room - excess)
            s = _fit(J, self.v, np.full(6, self.budget.a_crank), _cap(self.local.peak(self.v), left, np.inf))
            f = 1 - s * dt
            self.v *= max(f, 1 / over) if hot else max(f, 0.0)
            self.x = self.x + self.v * dt
            return
        a = self._shaped(J, room)
        a_cap = np.full(6, self.budget.a_crank)
        v = self.v + _fit(J, a, a_cap, _cap(self.local.peak(a), room)) * a * dt
        v *= _fit(J, v, w_cap)
        if dt > 0:
            a = (v - self.v) / dt
            v = self.v + _fit(J, a, a_cap, _cap(self.local.peak(a), room)) * a * dt
        self.v = v
        self.x = self.x + self.v * dt
        if not self.moving() and np.abs(self.target - self.x).max() < SNAP:
            self.x, self.v = self.target.copy(), np.zeros(6)

    def _shaped(self, J, room):
        """setpoint_kernel.shape_accel in numpy: its sums in its order (a loop, not BLAS's dot)."""
        assert self.local is not None
        e = self.target - self.x
        nn = 0.0
        for k in range(6):
            nn += e[k] * e[k]
        n = np.sqrt(nn)
        if n > 0:
            u = e / n
            A = kern.SHAPE * _fit(J, u, np.full(6, self.budget.a_crank), _cap(self.local.peak(u), room, np.inf))
            p = 2 * self.omega * 0.25
            lin = A / (p * p)
            if n > lin:
                return 2 * self.omega * (np.sqrt(2 * A * (n - lin / 2)) / n * e - self.v)
        return self.omega**2 * e - 2 * self.omega * self.v


@pytest.fixture(scope="module")
def budget(rig_json) -> StreamBudget:
    return StreamBudget(Dynamics(rig_json), RATE)


def _pair(budget, start=None):
    """A numpy filter and a kernel one on one budget that answers each pose once (so both see the same Local)."""
    memo, at = {}, budget.at

    class Shared:
        W, C, a_crank = budget.W, budget.C, budget.a_crank

        def at(self, pose):
            key = pose.tobytes()
            if key not in memo:
                memo[key] = at(pose)
            return memo[key]

    return Numpy(cast(StreamBudget, Shared()), start), StreamFilter(cast(StreamBudget, Shared()), start)


def _bits(a):
    return np.asarray(a, float).view(np.int64)


def _traj(ref):
    return TRAJ * (1 + np.abs(ref))


def _same(ref, new):
    same(new.x, ref.x, _traj(ref.x), "x")
    same(new.v, ref.v, _traj(ref.v), "v")


def _run(ref, new, ticks, commands, times=None):
    exact = mirrors_accelerate()
    knife = 0  # off Accelerate's order: ticks whose brake decision is an ulp's coin (not compared)
    for j in range(ticks):
        t = j / RATE if times is None else times(j)
        if j in commands:
            ref.set(commands[j])
            new.set(commands[j])
        if not exact:
            ref.x, ref.v = new.x.copy(), new.v.copy()  # one tick from the same state, not two diverging runs
        v0 = new.v.copy()
        x_ref, x_new = ref.at(t), new.at(t)
        if exact:
            same(x_new, x_ref, what=f"tick {j}")
            _same(ref, new)
            continue
        # The brake threshold is 1 + OVER_EPS (issue #331): the clamp's 1 ± ulp no longer decides the branch. A tick
        # whose `over` lies within NOISE of the threshold itself could still differ across BLAS sum orders (the
        # noise is ~1e-15, measured), so only that band is skipped: none on the synthetic run.
        over = 1 / _fit(ref.local.J, v0, np.full(6, ref.budget.W), np.inf)
        if abs(over - (1 + kern.OVER_EPS)) < NOISE:
            knife += 1
            continue
        _same(ref, new)
        same(x_new, x_ref, _traj(x_ref), f"tick {j}")
    assert knife == 0, (
        f"{knife} of {ticks} ticks sat on the brake threshold within {NOISE}: the sum order decides their branch"
    )


def test_a_sway_then_a_held_target_settling_to_still_is_the_numpy_filters(budget):
    ref, new = _pair(budget)
    sway = SCENARIOS["sway"].trajectory
    commands = {j: sway(j / RATE) for j in range(0, 1600, 24)}
    commands[1600] = sway(2.0)
    _run(ref, new, 3 * RATE + 1000, commands)  # the sway, then held: 1.6 s to settle on it
    assert np.array_equal(new.x, new.target) and not new.v.any() and not new.moving()


def test_a_slider_jumping_one_axis_at_a_time_is_the_numpy_filters(budget):
    ref, new = _pair(budget)
    cmd, commands = np.zeros(6), {}
    for k, (axis, x) in enumerate([[0, 25], [1, -15], [5, 20], [0, -25], [1, 15], [5, -20], [0, 25], [3, 12]]):
        cmd = cmd.copy()
        cmd[axis] = x
        commands[200 * k] = cmd
    _run(ref, new, 8 * RATE, commands)


def test_taken_over_past_the_ceiling_the_brake_is_the_numpy_filters(budget):
    ref, new = _pair(budget)
    vz = 2 * budget.W / np.abs(budget.at(np.array([0, 0, 5, 0, 0, 0.0])).J[:, 2]).max()
    for f in (ref, new):
        f.reset([0, 0, 5, 0, 0, 0], [0, 0, vz, 0, 0, 0])
    _run(ref, new, 2 * RATE, {0: np.array([0, 0, 40, 0, 0, 0.0])})
    assert ref.braked > 20  # the branch ran


def test_a_clock_going_back_a_long_gap_and_a_jittery_drag_are_the_numpy_filters(budget):
    ref, new = _pair(budget)
    rng = np.random.default_rng(3)
    commands = {j: rng.uniform(-1, 1, 6) * [20, 20, 12, 8, 8, 12] for j in range(0, 1200, 13)}
    skew = lambda j: j / RATE - (0.003 if j == 800 else 0.0) + (0.5 if j >= 1000 else 0.0)
    _run(ref, new, 1600, commands, skew)


def test_a_tick_rebinds_x_and_v_and_never_writes_into_them(budget):
    # a copy.copy(filter) rolls a failed rebuild back: ticks rebind, never write into x and v
    _, new = _pair(budget)
    new.omega = 50.0  # (still on its way at tick 200: at the default 80 it has settled)
    new.set([5, 0, 3, 0, 0, 0])
    for j in range(100):
        new.at(j / RATE)
    saved, (x, v) = copy.copy(new), (new.x.copy(), new.v.copy())
    for j in range(100, 200):
        new.at(j / RATE)
    assert np.array_equal(saved.x, x) and np.array_equal(saved.v, v) and new.moving()


def _ratio(got, ref):
    """cap/|J u| ratios: exact on Accelerate's order; elsewhere the |J u| sums differ by an ulp or so, and a
    ratio by 1e-9 of itself (random data does not cancel a sum below ~1e-6 of its terms)."""
    if np.isinf(ref):
        assert got == ref
    else:
        same(got, ref, 1e-9 * abs(ref), "fit")


def _random_local(rng):
    wide = lambda *shape: rng.normal(size=shape) * 10.0 ** rng.integers(-3, 4, size=shape)
    A, V, y = wide(6, 6), wide(6, 6), wide(600, 6)
    return Local(J=wide(6, 6), A=A, V=V, y=y, VA=V.T @ A, room=np.abs(wide(6)) + 1e-3)


def test_the_hand_written_reductions_are_numpys_blas_on_random_data():
    rng = np.random.default_rng(7)
    pk, c, d = np.empty(6), np.empty(6), np.empty(6)
    for _ in range(300):
        L = _random_local(rng)
        P = kern.pack(L.J, L.A, L.VA, L.V, L.room)
        a = rng.normal(size=6) * 10.0 ** rng.integers(-3, 4, size=6)
        kern._peak(P, L.y, a, pk, c)
        scale = np.maximum(
            np.abs(L.A) @ np.abs(a), ((np.abs(L.y) * (np.abs(L.VA) @ np.abs(a))) @ np.abs(L.V).T).max(axis=0)
        )
        same(pk, L.peak(a), 8 * EPS * scale, "peak")  # 6 terms a sum, two sums deep
        W = float(abs(rng.normal())) + 1e-3
        for s_max in (1.0, np.inf):
            _ratio(kern._fit(P, a, W, s_max, d), _fit(L.J, a, np.full(6, W), s_max))
        cap = np.abs(rng.normal(size=6)) + 1e-3
        assert kern._cap(np.abs(L.A @ a), cap, 1.0) == _cap(
            np.abs(L.A @ a), cap, 1.0
        )  # the same input: no sum of its own


def test_at_rest_on_the_target_the_step_is_the_target_without_work():
    z = np.zeros(6)
    t = np.array([1.0, -2.0, 0.0, 0.5, 0.0, -0.0])
    nx, nv = np.full(6, np.nan), np.full(6, np.nan)
    kern.step(
        t.copy(),
        z,
        t,
        np.zeros(kern.PACK),
        np.zeros((1, 6)),
        1.0,
        1.0,
        np.inf,
        625.0,
        50.0,
        1 / RATE,
        nx,
        nv,
        np.empty(kern.SCRATCH),
        False,
    )
    assert np.array_equal(_bits(nx), _bits(t)) and np.array_equal(_bits(nv), _bits(z))


class _Fixed:
    """The budget constants tests/kernel_inputs.py's setpoint_run ticks with; the twin is handed its Local, never asks for one."""

    W, C, a_crank = SP_W, SP_C, SP_AC

    def at(self, pose):
        raise AssertionError("the twin's budget is given, not asked")


def _numpy_tick(x, v, target, J, parts, y, dt, braking):
    """One tick of the numpy filter from the given state and budget: `Numpy.at` with the clock set so that it integrates dt and does not refresh."""
    A, V, VA, room = parts
    f = Numpy(
        cast(StreamBudget, _Fixed()), x, omega=50.0
    )  # (tests/kernel_inputs.py setpoint_run steps the kernel at ωn 50)
    f.v, f.target, f.braking = v.copy(), target.copy(), braking
    f.local = Local(J=J, A=A, V=V, y=y, VA=VA, room=room)
    f.last, f.since = 0.0, dt
    return f.at(dt), f.v


def test_the_kernel_is_pinned_on_every_platform(golden):
    """The kernel's ticks are one record for every platform (the kernel calls no libm); where numpy is exact it agrees on each tick first.
    The numpy twin and the tolerance branch above are untouched: the filter is live and safety-relevant, and numpy is its independent second version."""
    got = setpoint_run(twin=_numpy_tick if mirrors_accelerate() else None)
    assert (
        got["over"] > 100 and got["braking"] > 100 and got["at_cap"] > 50
    )  # the braking branch ran in both of its ways, and ticks sat at the cap
    golden("setpoint", got, shared=True)


def _over_in_order(J, v, order) -> float:
    """The kernel's `over` (1/(W/max|J·v|)) with J·v summed left to right in `order`: one of the sum orders the platforms' BLAS may use."""
    m = 0.0
    for i in range(6):
        s = 0.0
        for k in order:
            s += J[i][k] * v[k]
        m = max(m, abs(s))
    return m / SP_W  # (m 0 at rest: the kernel's over is 0 there too)


def test_the_brake_decision_is_the_same_under_any_sum_order():
    """At every tick of setpoint_run: the branch (over > 1 + OVER_EPS) that the kernel's own sum picks is the one every other summation
    order picks: reversed, eight shuffles, and the kernel's over perturbed by ±4 ulp (issue #331). Before the threshold was 1 + OVER_EPS,
    the clamp's ulp decided 19 ticks of this run."""
    rng = np.random.default_rng(9)
    orders = [list(range(6))[::-1]] + [list(rng.permutation(6)) for _ in range(8)]
    checked, mismatches = [0], []

    def probe(j, v, J, over_k):
        hot = over_k > 1 + kern.OVER_EPS
        Jl, vl = J.tolist(), v.tolist()
        alts = [_over_in_order(Jl, vl, o) for o in orders]
        alts += [over_k * (1 + s * 4 * np.finfo(float).eps) for s in (-1.0, 1.0)]
        for alt in alts:
            if (alt > 1 + kern.OVER_EPS) != hot:
                mismatches.append((j, over_k, alt))
        checked[0] += 1

    got = setpoint_run(probe=probe)
    assert checked[0] == got["n"] and not mismatches, (
        f"{len(mismatches)} ticks' brake decision depends on the sum order: {mismatches[:3]}"
    )


def test_braking_still_triggers_for_a_real_overshoot_and_not_for_the_cap():
    """The brake is the branch that scales v uniformly (nv ∝ v); the spring branch does not. Over the cap by 1e-6 (a real overshoot)
    and by 10·OVER_EPS it brakes; within OVER_EPS of the cap (1e-13, what the clamp leaves) it does not."""
    from tests.kernel_inputs import Mix, sp_catch_up, sp_pack

    J, P, _ = sp_pack(Mix(5))
    y = sp_catch_up(Mix(5))
    S = np.empty(kern.SCRATCH)
    target = np.full(6, 0.3)

    def braked(delta):
        v = np.array([1.0, -0.5, 0.25, 0.0, 0.7, -0.2])
        d = np.abs(J @ v).max()
        v = v * (SP_W * (1 + delta) / d)  # the crank rate at 1 + delta of the ceiling
        nx, nv = np.empty(6), np.empty(6)
        kern.step(np.zeros(6), v, target, P, y, SP_W, SP_C, SP_AC, 50.0 * 50.0, 2.0 * 50.0, 1 / RATE, nx, nv, S, False)
        ratio = nv[np.abs(v) > 0] / v[np.abs(v) > 0]
        return bool(np.ptp(ratio) < 1e-9)  # nv ∝ v: the brake

    assert braked(1e-6) and braked(10 * kern.OVER_EPS)
    assert not braked(1e-13)
