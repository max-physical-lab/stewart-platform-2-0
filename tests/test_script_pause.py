"""Script runner: one script clock (host/session/scriptrun.py Progress) under both rigs' runs. A pause eases the progress to rest and holds it; a
resume eases it back and carries on from where it stopped. Pure: no simulator, no link."""

from types import SimpleNamespace

import numpy as np
import pytest

from host.base.rigdata import EASE
from host.session.scenarios import SCENARIOS
from host.session.scriptrun import AtHome, Progress, ScriptRun


def test_the_clock_holds_on_a_pause_and_carries_on_on_a_resume():
    p = Progress(10.0, ease=0.5)
    t = 0.0
    for _ in range(100):  # 0.1 s running
        t += 0.001
        p.advance(t)
    before = p.prog
    p.want = False
    for _ in range(2000):  # 2 s paused: the rate eases to 0 in 0.5 s, then the progress holds
        t += 0.001
        p.advance(t)
    held = p.prog
    assert p.rate == 0.0 and held - before < 0.5 * 0.5 + 1e-9  # no more than the ease's own travel
    for _ in range(1000):
        t += 0.001
        p.advance(t)
    assert p.prog == held  # still held
    p.want = True
    for _ in range(2000):
        t += 0.001
        p.advance(t)
    assert p.prog > held + 1.0  # carried on


def test_a_platform_script_pauses_on_its_clock_and_is_still_on_its_home_first():
    class Home:  # the way home: a time-based move (host/rules/plan.py's planned move has T, end and a call)
        T, end = 0.2, np.zeros(6)

        def __call__(self, tau):
            return np.full(6, tau)

    home, still = Home(), SimpleNamespace(setpoint=np.zeros(6))
    run = ScriptRun("sway", home, t0=0.0)  # a 3 s script: room to pause and resume
    assert np.allclose(run.pose(0.1, still), np.full(6, 0.1))  # going home
    t = 0.2
    for _ in range(300):  # the script's first 0.3 s
        t += 0.001
        run.pose(t, still)
    before = run.elapsed(t)
    assert before > 0.25
    assert not run.standing
    run.progress.want = False  # a pause (script.pause)
    run.pose(t + 0.001, still)
    assert not run.standing  # (it still slows down)
    for _ in range(3000):
        t += 0.001
        run.pose(t, still)
    held = run.elapsed(t)
    assert run.standing
    assert (
        held - before <= EASE / 2 + 0.01 and held < SCENARIOS["heave"].duration
    )  # the ease's own travel (EASE/2 from full speed to rest)
    run.progress.want = True
    for _ in range(1000):  # a second: the ease back to full speed (EASE) and then full speed
        t += 0.001
        run.pose(t, still)
    assert run.elapsed(t) > held + 0.5  # the script goes on
    assert not run.standing


def test_a_pause_on_the_way_home_holds_there_and_a_run_starts_where_it_is_installed():
    class Home:
        T, end = 2.0, np.zeros(6)

        def __call__(self, tau):
            return np.full(6, tau)

    run, still = ScriptRun("sway", Home(), t0=0.0), SimpleNamespace(setpoint=np.zeros(6))
    run.rebase(1.0)  # (built a second before it was installed: its first pose is still the way's first)
    assert np.allclose(run.pose(1.0, still), 0.0) and run.elapsed(1.0) == -2.0
    t = 1.0
    for _ in range(500):
        t += 0.001
        run.pose(t, still)
    assert np.allclose(run.pose(t, still), 0.5) and run.elapsed(t) == pytest.approx(-1.5)
    run.progress.want = False
    for _ in range(3000):
        t += 0.001
        run.pose(t, still)
    held = run.pose(t, still)
    assert 0.5 < held[0] <= 0.5 + EASE / 2 + 0.01 and run.elapsed(t) < 0  # at rest on its way, the script not begun
    run.progress.want = True
    for _ in range(3000):
        t += 0.001
        run.pose(t, still)
    assert run.elapsed(t) > 0


def test_a_run_asks_for_the_table_s_pose_to_the_bit():
    """What the host sends is the script at the run's clock about the pose it starts from, not a copy resampled on the way
    (what the daemon makes of it: tests/test_routine_emu.py)."""
    start = np.array([0.1, -0.2, 32.5, 0.3, 0.0, 0.7])
    run, still = ScriptRun("sway", AtHome(start), 14.249634486), SimpleNamespace(setpoint=start)
    t = 14.249634486
    while not run.over(t):
        t += 0.0051
        asked = run.pose(t, still)
        at = min(t - 14.249634486, run.script.duration)
        assert run.elapsed(t) == pytest.approx(at, abs=1e-9)
        assert np.array_equal(asked, start + run.script.trajectory(run.elapsed(t)))


def played(command, pause=()):
    """`sway` run from home at 200 looks a second; `command(t, asks)` is where the machine's setpoint is, from what was asked so far. -> the run"""
    run, host, asks = (
        ScriptRun("sway", AtHome(np.zeros(6)), 0.0),
        SimpleNamespace(setpoint=np.zeros(6)),
        [],
    )
    t = 0.0
    while not run.over(t) and t < 60.0:
        t += 0.005
        run.progress.want = not any(a < t < b for a, b in pause)
        asks.append(run.pose(t, host))
        host.setpoint = command(t, asks)
    assert run.over(t)
    return run


def test_a_run_the_machine_followed_is_done_with_the_filter_s_lag_and_through_a_pause():
    assert played(lambda t, asks: asks[-1]).outcome() == "done"
    assert played(lambda t, asks: asks[-min(len(asks), 8)]).outcome() == "done"  # (40 ms behind)
    assert played(lambda t, asks: asks[-1], pause=[(0.5, 2.0)]).outcome() == "done"


def test_a_run_whose_command_froze_or_ended_elsewhere_is_not_done():
    """#1811: the daemon's command stood still for 1.6 s of a sweep (#1809) and came to rest 3.3 mm off; both runs were recorded `done`."""
    frozen: list = []

    def freeze(t, asks):
        if 0.6 < t < 1.4:
            frozen.append(asks[-1]) if not frozen else None
            return frozen[0]
        return asks[-1]

    said = played(freeze)
    assert said.followed.worst > said.followed.e and said.followed.since is not None
    assert said.outcome().startswith("off its path by ") and said.outcome().endswith(" s in")
    assert (
        said.followed.since is not None and 0.6 < said.followed.since < 1.4
    )  # (when it first left, not when it was last off)
    beside = np.array([0, 0, 3.34, 0, 0, 0.0])
    assert played(lambda t, asks: asks[-1] + beside).outcome().startswith("off its path by 3.3 mm")
    assert played(lambda t, asks: np.full(6, np.nan)).outcome() != "done"
    tilted = np.array([0, 0, 0, 1.0, 0, 0])  # (deg: a tilt alone, 150 mm * 1 deg = 2.6 mm at the rim)
    assert played(lambda t, asks: asks[-1] + tilted).outcome().startswith("off its path by 2.6 mm")
