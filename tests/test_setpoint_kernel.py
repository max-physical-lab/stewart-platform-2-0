"""The stream filter's numba step (host/setpoint_kernel.py) against the numpy it replaced, bit for bit:
the filter's x and v after every tick on real budgets (a sway, a jumping slider, a takeover past W that
brakes, a held target settling to still, a clock going back, a long gap), and the two reductions it writes
out by hand (numpy's BLAS: A·u and (y∘c)·Vᵀ) on random data of wide dynamic range. If the BLAS of a machine
orders its sums differently, the primitives fail first, naming it."""

import copy

import numpy as np
import pytest

from host import setpoint_kernel as kern
from host.dynamics import Dynamics
from host.streambudget import Local, StreamBudget
from host.scripts import SCRIPTS
from host.setpoint import BRAKE_MIN, MAX_DT, REFRESH, SNAP, StreamFilter

RATE = 800


def _cap(d, cap, s_max=1.0):
    with np.errstate(divide="ignore"):
        return float(min(s_max, np.min(np.where(d > 0, cap / d, np.inf))))


def _fit(M, u, cap, s_max=1.0):
    return _cap(np.abs(M @ u), cap, s_max)


class Numpy(StreamFilter):
    """host/setpoint.py as it was before the kernel (numpy: `Local.peak`, `@`), its tick verbatim."""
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
        dt = 0.0 if self.last is None else min(max(0.0, t - self.last), MAX_DT)
        self.last = t if self.last is None else max(self.last, t)
        self._refresh(self.last)
        J, room = self.local.J, self.local.room
        w_cap = np.full(6, self.budget.W)
        over = 1 / _fit(J, self.v, w_cap, np.inf)
        if over > 1:
            self.braked += 1
            left = np.maximum(BRAKE_MIN * room, room - (over - 1) * self.budget.C)
            s = _cap(self.local.peak(self.v), left, np.inf)
            self.v *= max(1 - s * dt, 1 / over)
            self.x = self.x + self.v * dt
            return self.x.copy()
        a = self.omega ** 2 * (self.target - self.x) - 2 * self.omega * self.v
        v = self.v + _cap(self.local.peak(a), room) * a * dt
        v *= _fit(J, v, w_cap)
        if dt > 0:
            a = (v - self.v) / dt
            v = self.v + _cap(self.local.peak(a), room) * a * dt
        self.v = v
        self.x = self.x + self.v * dt
        if not self.moving() and np.abs(self.target - self.x).max() < SNAP:
            self.x, self.v = self.target.copy(), np.zeros(6)
        return self.x.copy()


@pytest.fixture(scope="module")
def budget(rig_json) -> StreamBudget:
    return StreamBudget(Dynamics(rig_json), RATE)


def _pair(budget, start=None):
    """A numpy filter and a kernel one on one budget that answers each pose once (so both see the same Local)."""
    memo, at = {}, budget.at

    class Shared:
        W, C = budget.W, budget.C

        def at(self, pose):
            key = pose.tobytes()
            if key not in memo:
                memo[key] = at(pose)
            return memo[key]
    return Numpy(Shared(), start), StreamFilter(Shared(), start)


def _bits(a):
    return np.asarray(a, float).view(np.int64)


def _same(ref, new):
    assert np.array_equal(_bits(ref.x), _bits(new.x)) and np.array_equal(_bits(ref.v), _bits(new.v)), (ref.x, new.x, ref.v, new.v)


def _run(ref, new, ticks, commands, times=None):
    for j in range(ticks):
        t = j / RATE if times is None else times(j)
        if j in commands:
            ref.set(commands[j])
            new.set(commands[j])
        x_ref, x_new = ref.at(t), new.at(t)
        assert np.array_equal(_bits(x_ref), _bits(x_new)), (j, x_ref, x_new)
        _same(ref, new)


@pytest.mark.pinned  # the hand-written sums follow this Mac's Accelerate BLAS order; Linux OpenBLAS sums differently
def test_a_sway_then_a_held_target_settling_to_still_is_the_numpy_filters(budget):
    ref, new = _pair(budget)
    sway = SCRIPTS["sway"].trajectory
    commands = {j: sway(j / RATE) for j in range(0, 1600, 24)}
    commands[1600] = sway(2.0)
    _run(ref, new, 3 * RATE + 1000, commands)  # the sway, then held: 1.6 s to settle on it
    assert np.array_equal(new.x, new.target) and not new.v.any() and not new.moving()


@pytest.mark.pinned  # the hand-written sums follow this Mac's Accelerate BLAS order; Linux OpenBLAS sums differently
def test_a_slider_jumping_one_axis_at_a_time_is_the_numpy_filters(budget):
    ref, new = _pair(budget)
    cmd, commands = np.zeros(6), {}
    for k, (axis, x) in enumerate([[0, 25], [1, -15], [5, 20], [0, -25], [1, 15], [5, -20], [0, 25], [3, 12]]):
        cmd = cmd.copy()
        cmd[axis] = x
        commands[200 * k] = cmd
    _run(ref, new, 8 * RATE, commands)


@pytest.mark.pinned  # the hand-written sums follow this Mac's Accelerate BLAS order; Linux OpenBLAS sums differently
def test_taken_over_past_the_ceiling_the_brake_is_the_numpy_filters(budget):
    ref, new = _pair(budget)
    vz = 2 * budget.W / np.abs(budget.at(np.array([0, 0, 5, 0, 0, 0.0])).J[:, 2]).max()
    for f in (ref, new):
        f.reset([0, 0, 5, 0, 0, 0], [0, 0, vz, 0, 0, 0])
    _run(ref, new, 2 * RATE, {0: np.array([0, 0, 40, 0, 0, 0.0])})
    assert ref.braked > 20  # the branch ran


@pytest.mark.pinned  # the hand-written sums follow this Mac's Accelerate BLAS order; Linux OpenBLAS sums differently
def test_a_clock_going_back_a_long_gap_and_a_jittery_drag_are_the_numpy_filters(budget):
    ref, new = _pair(budget)
    rng = np.random.default_rng(3)
    commands = {j: rng.uniform(-1, 1, 6) * [20, 20, 12, 8, 8, 12] for j in range(0, 1200, 13)}
    skew = lambda j: j / RATE - (0.003 if j == 800 else 0.0) + (0.5 if j >= 1000 else 0.0)  # noqa: E731
    _run(ref, new, 1600, commands, skew)


def test_a_tick_rebinds_x_and_v_and_never_writes_into_them(budget):
    # host/commands.py keeps copy.copy(filter) to roll a failed rebuild back: ticks rebind, never write into x and v
    _, new = _pair(budget)
    new.set([5, 0, 3, 0, 0, 0])
    for j in range(100):
        new.at(j / RATE)
    saved, (x, v) = copy.copy(new), (new.x.copy(), new.v.copy())
    for j in range(100, 200):
        new.at(j / RATE)
    assert np.array_equal(saved.x, x) and np.array_equal(saved.v, v) and new.moving()


def _random_local(rng):
    wide = lambda *shape: rng.normal(size=shape) * 10.0 ** rng.integers(-3, 4, size=shape)  # noqa: E731
    A, V, y = wide(6, 6), wide(6, 6), wide(600, 6)
    return Local(J=wide(6, 6), A=A, V=V, y=y, VA=V.T @ A, room=np.abs(wide(6)) + 1e-3)


@pytest.mark.pinned  # the hand-written sums follow this Mac's Accelerate BLAS order; Linux OpenBLAS sums differently
def test_the_hand_written_reductions_are_numpys_blas_on_random_data():
    rng = np.random.default_rng(7)
    pk, c, d = np.empty(6), np.empty(6), np.empty(6)
    for _ in range(300):
        L = _random_local(rng)
        P = kern.pack(L.J, L.A, L.VA, L.V, L.room)
        a = rng.normal(size=6) * 10.0 ** rng.integers(-3, 4, size=6)
        kern._peak(P, L.y, a, pk, c)
        assert np.array_equal(_bits(pk), _bits(L.peak(a))), "peak: numpy's BLAS sums in another order here (host/setpoint_kernel.py)"
        W = float(abs(rng.normal())) + 1e-3
        for s_max in (1.0, np.inf):
            assert kern._fit(P, a, W, s_max, d) == _fit(L.J, a, np.full(6, W), s_max)
        cap = np.abs(rng.normal(size=6)) + 1e-3
        assert kern._cap(np.abs(L.A @ a), cap, 1.0) == _cap(np.abs(L.A @ a), cap, 1.0)


def test_at_rest_on_the_target_the_step_is_the_target_without_work():
    z = np.zeros(6)
    t = np.array([1.0, -2.0, 0.0, 0.5, 0.0, -0.0])
    nx, nv = np.full(6, np.nan), np.full(6, np.nan)
    kern.step(t.copy(), z, t, np.zeros(kern.PACK), np.zeros((1, 6)), 1.0, 1.0, 625.0, 50.0, 1 / RATE, nx, nv, np.empty(kern.SCRATCH))
    assert np.array_equal(_bits(nx), _bits(t)) and np.array_equal(_bits(nv), _bits(z))
