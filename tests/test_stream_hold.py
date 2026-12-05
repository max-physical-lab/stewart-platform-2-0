"""The stream's targets played back a spacing late (host/rules/playout.py, through host/rules/setpoint.py StreamFilter.set; #390): the
page's staircase reaches the spring as a continuous line, so the commanded acceleration does not jump ωn²·Δr at every stair; the delay
is found from the spacings; a pause, a repeat, several targets in one tick and a target before the first tick each are as set() says."""

import numpy as np
import pytest

from host.base.rate import HOST_HZ
from host.rules.playout import HOLD_MAX, WARP
from host.rules.setpoint import OMEGA, StreamFilter
from host.rules.streamparts import CrankBudget

H = 1 / HOST_HZ
SPEED = 50.0  # units/s on x: the hand's ramp


def _filter(hold=HOLD_MAX) -> StreamFilter:
    return StreamFilter(CrankBudget(1e6, 1e9), np.zeros(6), omega=OMEGA, hold=hold)  # a budget that never binds: the spring alone


def _stairs(f: StreamFilter, every: float, secs: float = 1.0, pause=(1e9, 1e9), jitter=0.0, seed=0):
    """A hand's ramp of SPEED on x (held still within `pause`) sent as a staircase every `every` s (± jitter, none while it is still);
    per tick (t, x, the spring's target)."""
    rng = np.random.default_rng(seed)
    t, nxt, out = 0.0, 0.0, []
    for _ in range(int(secs * HOST_HZ)):
        t += H
        if t >= nxt and not pause[0] <= t < pause[1]:
            f.set(np.r_[SPEED * (t - np.clip(t - pause[0], 0, pause[1] - pause[0])), np.zeros(5)])
            nxt = t + every + rng.uniform(-jitter, jitter)
        x = f.at(t)[0]
        out.append((t, x, f.target[0]))
    return np.array(out)


@pytest.mark.parametrize("every", [1 / 60, 1 / 30])
def test_a_staircase_is_followed_without_the_stairs_acceleration_jumps(every):
    """The acceleration's largest tick-to-tick change on a ramp sent as stairs: each stair a step, it jumps by ωn²·Δr; played back, not."""

    def worst_jump(hold):
        x = _stairs(_filter(hold), every, jitter=0.003)[int(0.3 * HOST_HZ) :, 1]  # (past the start)
        return np.abs(np.diff(x, 3)).max() / H**3

    assert worst_jump(0.0) > 10 * worst_jump(HOLD_MAX)


def test_a_steady_staircase_is_played_back_as_its_line_one_spacing_late():
    """On a steady staircase the spring's target is the hand's ramp itself, late by the spacing found (no stairs left in it)."""
    f = _filter()
    run = _stairs(f, 1 / 60, secs=1.5)[int(1.0 * HOST_HZ) :]
    late = run[:, 0] - run[:, 2] / SPEED
    spacing = np.ceil(HOST_HZ / 60) * H  # (the stairs fall on ticks: 14 of them)
    assert f.play.delay() == pytest.approx(spacing + H)  # (and the tick a target is stamped before it came: playout.py)
    # steady to µs (the clock still closing its last µs, SLEW), where a stair would be a spacing; late by the spacing (D less the stamp's tick)
    assert late.max() - late.min() < 1e-5 and late.mean() == pytest.approx(spacing, abs=1e-5)


def test_the_target_is_continuous_through_jitter_a_pause_and_a_change_of_cadence():
    """Jittered drags, the hand still for 0.3 s, then the slider's cadence: the spring's target never jumps (its step per tick stays within
    the hand's speed, sped up at most WARP while the playout clock catches up, with the line's slope over a short spacing on top)."""
    f = _filter()
    a = _stairs(f, 1 / 60, secs=1.0, pause=(0.5, 0.8), jitter=0.004)
    step = np.abs(np.diff(a[int(0.1 * HOST_HZ) :, 2])) / H
    assert step.max() < 2.5 * SPEED * (1 + WARP)
    for k in range(int(0.5 * HOST_HZ)):  # the slider's cadence from here
        t = 1.0 + (k + 1) * H
        if k % 27 == 0:
            f.set(np.r_[SPEED * (t - 0.3), np.zeros(5)])
        prev = f.target[0]
        f.at(t)
        assert abs(f.target[0] - prev) / H < 2.5 * SPEED * (1 + WARP)


def test_after_a_pause_a_target_is_reached_within_hold_max():
    f = _filter()
    for k in range(1, 400):
        f.at(k * H)
    f.set(np.r_[10.0, np.zeros(5)])
    t0 = 399 * H
    reached = None
    for k in range(400, 400 + int(2 * HOLD_MAX * HOST_HZ)):
        f.at(k * H)
        if reached is None and f.target[0] == 10.0:
            reached = k * H - t0
    assert reached is not None and HOLD_MAX - H <= reached <= HOLD_MAX + H + 1e-9


def test_the_same_target_again_is_no_new_one():
    f = _filter()
    f.at(0.0)
    f.set(np.r_[1.0, np.zeros(5)])
    for k in range(1, 100):
        f.at(k * H)
    assert f.target[0] == 1.0
    f.set(np.r_[1.0, np.zeros(5)])
    f.at(100 * H)
    assert f.target is f.goal and f.target[0] == 1.0 and len(f.play.pts) == 1


def test_several_targets_in_one_tick_are_the_latest_without_a_jump():
    """The wall hands a walk's poses at once (host/served/realwall.py): the latest stands for them, reached on the line, not by a step."""
    f = _filter()
    f.at(0.0)
    f.set(np.r_[1.0, np.zeros(5)])
    f.set(np.r_[2.0, np.zeros(5)])
    f.set(np.r_[3.0, np.zeros(5)])
    xs = []
    for k in range(1, int(2 * HOLD_MAX * HOST_HZ)):
        f.at(k * H)
        xs.append(f.target[0])
    xs = np.array(xs)
    assert np.array_equal(f.goal, np.r_[3.0, np.zeros(5)]) and xs[-1] == 3.0
    assert np.all(np.diff(xs) >= 0) and np.diff(xs).max() <= 3.0 * H / HOLD_MAX * (1 + WARP) + 1e-9


def test_before_the_first_tick_a_target_is_taken_at_once():
    f = _filter()
    f.set(np.r_[1.0, np.zeros(5)])
    assert f.target[0] == 1.0 and f.goal[0] == 1.0


def test_hold_zero_is_each_target_a_step():
    f = _filter(0.0)
    f.at(0.0)
    f.at(H)
    f.set(np.r_[1.0, np.zeros(5)])
    assert f.target[0] == 1.0
