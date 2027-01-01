"""Script runner: one script clock (host/session/scriptrun.py Progress) under both rigs' runs: the way home first, the
table's poses to the bit, and whether the machine followed. Pure: no simulator, no link."""

from types import SimpleNamespace

import numpy as np
import pytest

from host.served import realwatch
from host.session.scriptrun import AtHome, ScriptRun
from tests.livestub import host_stub, live_stub, rt_runner_stub, session_stub
from tests.manualclock import ManualClock


def test_a_run_starts_where_it_is_installed_and_goes_home_before_its_script():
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
    for _ in range(2000):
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


def played(command):
    """`sway` run from home at 200 looks a second; `command(t, asks)` is where the machine's setpoint is, from what was asked so far. -> the run"""
    run, host, asks = (
        ScriptRun("sway", AtHome(np.zeros(6)), 0.0),
        SimpleNamespace(setpoint=np.zeros(6)),
        [],
    )
    t = 0.0
    while not run.over(t) and t < 60.0:
        t += 0.005
        asks.append(run.pose(t, host))
        host.setpoint = command(t, asks)
    assert run.over(t)
    return run


def test_a_run_the_machine_followed_is_done_with_the_filter_s_lag():
    assert played(lambda t, asks: asks[-1]).outcome() == "done"
    assert played(lambda t, asks: asks[-min(len(asks), 8)]).outcome() == "done"  # (40 ms behind)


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


@pytest.mark.parametrize(
    ("gap", "bursts", "outcome"),
    [
        (0.09, (0,), "done"),
        (0.4, (0,), "stood still for 0.35 s in all"),
        (0.9, (0,), "stood still for 0.85 s in all"),
        (1.4, (0,), "stood still for 1.35 s in all"),
        (0.4, (1,), "stood still for 0.40 s in all"),
        (0, (12, 12), "stood still for 1.03 s in all"),
        (0, (23,), "the host was too slow to send the script's targets: none got through for 1 s"),
    ],
)
def test_a_run_whose_host_waited_goes_on_from_where_it_stood_and_says_so(gap, bursts, outcome):
    """The recording's windows are cut from the run's start: a run late against them is not `done` (host/calrun/calmarks.py collects no such one)."""
    clock, held = ManualClock(), []

    class Run(ScriptRun):
        work = 0.0

        def pose(self, t, host):
            ask = super().pose(t, host)
            clock.sleep(self.work)
            return ask

    run = Run("sway", AtHome(np.zeros(6)), 0.0)
    host = host_stub(power="on", mode=run)
    runner = rt_runner_stub(host=host, clock=clock)
    session = session_stub(host=host, runner=runner, machine=runner.machine)
    live = live_stub(session=session, hold=lambda why, ends: held.append(why))

    def send(dt):
        clock.sleep(dt)
        before = run.elapsed(clock.t)
        runner.orders.step()
        assert host.asked[-1][0] == clock.t
        host.setpoint = host.asked[-1][1]
        assert run.elapsed(clock.t) - before <= 0.05 + 1e-9

    for _ in range(200):
        send(0.005)
    clock.sleep(gap)
    realwatch.watch(live)
    assert not held
    for n in bursts:  # n slow passes followed by one send
        run.work = 0.046
        before = run.elapsed(clock.t)
        for i in range(n):
            clock.sleep(0.001)
            runner.orders.step()
            assert run.elapsed(clock.t) == before
            realwatch.watch(live)
            if held:
                assert i == 22 and held == [outcome] and run.outcome() == outcome
                return
        run.work = 0.0
        send(0)
    while not run.over(clock.t):
        send(0.005)
    assert run.outcome() == outcome
