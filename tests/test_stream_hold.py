"""The stream's targets played back a spacing late (host/rules/playout.py, through host/rules/setpoint.py StreamFilter.set; #390): the
page's staircase reaches the spring as a continuous line, so the commanded acceleration does not jump ωn²·Δr at every stair; the delay
is found from the spacings; a pause, a repeat, several targets in one tick and a target before the first tick each are as set() says."""

import numpy as np
import pytest

from host.base.rate import HOST_HZ
from host.rules import playout
from host.rules.playout import HOLD_MAX, WARP
from host.rules.setpoint import OMEGA, StreamFilter
from host.rules.streamparts import CrankBudget

H = 1 / HOST_HZ
SPEED = 50.0  # units/s on x: the hand's ramp


def _filter(hold=HOLD_MAX) -> StreamFilter:
    return StreamFilter(
        CrankBudget(1e6, 1e9), np.zeros(6), omega=OMEGA, hold=hold
    )  # a budget that never binds: the spring alone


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


@pytest.mark.parametrize("omega", [50.0, 80.0, 120.0])
@pytest.mark.parametrize("jitter", [0.003, 0.006])
@pytest.mark.parametrize("every", [1 / 60, 1 / 30])
def test_a_jittered_staircase_has_a_bounded_jerk(every, jitter, omega):
    """#390, the numbers: the page's staircase (a drag every 17 ms, the slider every 33 ms, arrivals ± 3 / 6 ms) on a ramp of SPEED. The
    spring's jerk is ωn²·(the target's slope − v) − 2ωn·a: with each target a step it is ωn²·Δr per tick, a spike of ~every/H times
    ωn²·SPEED (measured 16-31 times at ωn 50-80, 1.7e6-1.0e7 units/s³ at SPEED 50); played back, the target is a line whose slope is
    at most a few times the hand's (playout.BUNCH keeps a late target's segment from being a step), so the jerk stays within 3·ωn²·SPEED
    (measured at most 2.8 over ωn 50-200, 17 ms-8 ms spacings, jitter up to 10 ms, 10 seeds). Worst of 3 seeds here."""
    bound = 3 * omega**2 * SPEED

    def worst(hold):
        out = []
        for seed in range(3):
            f = StreamFilter(CrankBudget(1e6, 1e9), np.zeros(6), omega=omega, hold=hold)
            x = _stairs(f, every, jitter=jitter, seed=seed)[int(0.3 * HOST_HZ) :, 1]
            out.append(np.abs(np.diff(x, 3)).max() / H**3)
        return max(out)

    assert worst(HOLD_MAX) < bound < worst(0.0)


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


def _fifo(f: StreamFilter, every: float, jitter: float, secs: float, seed: int):
    """The hand's ramp sent every `every` s, each handed over up to `jitter` s late but in order (a late one holds up the next: the wall's
    walk, the socket); per tick the spring's target."""
    rng = np.random.default_rng(seed)
    send = np.arange(0.0, secs, every)
    arrive = np.maximum.accumulate(send + rng.uniform(0, jitter, send.size))
    out, i = [], 0
    for k in range(1, int(secs * HOST_HZ)):
        t = k * H
        while i < send.size and arrive[i] <= t:
            f.set(np.r_[SPEED * send[i], np.zeros(5)])
            i += 1
        f.at(t)
        out.append(f.target[0])
    return np.array(out)


@pytest.mark.parametrize("every", [1 / 60, 1 / 30])
def test_targets_bunched_by_a_late_one_are_not_a_step(every):
    """In-order arrivals up to 20 ms late come a tick apart behind a late one: each is stamped at least half a spacing after the last
    (playout.py BUNCH), so the target's step per tick stays within a few times the hand's (stamped at arrival: 13 times on a drag)."""
    for seed in range(5):
        x = _fifo(_filter(), every, 0.02, 3.0, seed)[int(0.5 * HOST_HZ) :]
        assert np.abs(np.diff(x)).max() / (SPEED * H) < 4.0, seed


def test_bunching_never_drifts_the_playback_later(monkeypatch):
    """The stamps pushed later behind a late arrival come back to the arrivals: over 20 s of 40 ms in-order jitter on a drag the target
    is on average within 1 ms as late as stamped at the arrivals (measured 0.5-0.7 ms; 60 s: no trend), and never later than the
    jitter, the longest delay and its tick."""

    def lateness(bunch):
        monkeypatch.setattr(playout, "BUNCH", bunch)
        x = _fifo(_filter(), 1 / 60, 0.04, 20.0, 1)[int(2 * HOST_HZ) :]
        return np.arange(int(2 * HOST_HZ) + 1, int(2 * HOST_HZ) + 1 + x.size) * H - x / SPEED

    late, stamped = lateness(playout.BUNCH), lateness(0.0)
    assert 0.0 <= late.mean() - stamped.mean() < 1e-3 and late.max() < 0.04 + HOLD_MAX + 2 * H


def test_a_stall_past_max_dt_leaves_the_playback_on_the_hosts_clock():
    """A 1 s stall: the spring integrates at most MAX_DT of it, but the playout's clock is the host's: the next targets are played the
    spacing late at once, not 0.7-1 s late and caught up at WARP."""
    f = _filter()
    t, nxt, lates = 0.0, 0.0, []
    for k in range(int(3 * HOST_HZ)):
        t += H if k != int(HOST_HZ) else 1.0
        if t >= nxt:
            f.set(np.r_[SPEED * t, np.zeros(5)])
            nxt = t + 1 / 60
        f.at(t)
        lates.append(t - f.target[0] / SPEED)
    after = np.array(lates[int(HOST_HZ) + int(0.1 * HOST_HZ) :])  # (from 0.1 s past the stall)
    assert after.max() < HOLD_MAX + H


def test_a_clock_going_back_moves_nothing():
    f = _filter()
    f.at(0.0)
    f.set(np.r_[1.0, np.zeros(5)])
    for k in range(1, 20):
        f.at(k * H)
    x, target, clock = f.x.copy(), f.target.copy(), f.play.t
    f.at(5 * H)
    assert np.array_equal(f.x, x) and np.array_equal(f.target, target) and f.play.t == clock


def test_a_reset_mid_stream_drops_the_playback():
    """A move cutting in (reset): nothing played back is left to pull the spring on, the next target starts its line where it was reset."""
    f = _filter()
    a = _stairs(f, 1 / 60, secs=0.3)
    assert a[-1, 2] < SPEED * 0.3  # (playing back, behind the hand)
    f.reset(np.r_[-5.0, np.zeros(5)])
    f.at(1.0)
    assert f.target[0] == -5.0 and f.play.pts == []
    f.set(np.r_[0.0, np.zeros(5)])
    f.at(1.0 + H)
    assert -5.0 <= f.target[0] < -4.0  # (on its line from −5, not a step to 0)


def test_a_gravity_refusal_drops_the_playback_and_stops_short():
    """A target where gravity takes a drive's room: the stream stops at the last pose a budget held at; nothing played back pulls it on,
    and targets past the limit are not taken (holds)."""
    from host.rules.streamparts import GravityLimit

    class Gated(CrankBudget):
        def at(self, pose):
            if pose[0] >= 5.0:
                raise GravityLimit(pose, [0])
            return super().at(pose)

    f = StreamFilter(Gated(1e6, 1e9), np.zeros(6), omega=OMEGA, holds=lambda p: p[0] < 5.0)
    t, nxt = 0.0, 0.0
    for _ in range(int(1.0 * HOST_HZ)):
        t += H
        if t >= nxt:
            f.set(np.r_[SPEED * t, np.zeros(5)])
            nxt = t + 1 / 60
        f.at(t)
    assert f.take_refusal() is not None and f.blocked
    assert f.x[0] < 5.0 and f.target[0] == f.good[0] < 5.0 and f.play.pts == []


def test_the_playout_clock_bends_its_rate_by_at_most_a_quarter():
    """A change of cadence moves the delay; the playout clock catches up by running at most 25 % fast or slow (playout.py WARP, as the
    docs say), never by a jump: measured on the clock itself, and it does bend (the bound is reached, not vacuous)."""
    f = _filter()
    rates = []
    for k in range(1, int(2.0 * HOST_HZ)):
        t = k * H
        if k % (11 if t < 1.0 else 40) == 0:  # (a 73 Hz cadence, then 20 Hz: the delay grows by ~35 ms)
            f.set(np.r_[SPEED * t, np.zeros(5)])
        before = f.play.t
        f.at(t)
        if np.isfinite(before):
            rates.append((f.play.t - before) / H)
    rates = np.array(rates)
    assert rates.min() >= 0.75 - 1e-9 and rates.max() <= 1.25 + 1e-9
    assert (
        rates.min() < 0.9
    )  # (it slowed to take up the longer delay: the median moves in two steps, ~18 ms each, measured 0.82)
