"""The engine's status carries the loop's window (since the last run start, the runner's period.mark) next to the cumulative summary: a
slow period before a run's start is in the life's loop_ms_max and not in the window's (host/served/realrun.py period, host/cranklevel/rigengine.py snap)."""

from __future__ import annotations

from tests.test_crankrig_engine import Machine, engine, tick


def test_the_status_carries_the_window_and_the_cumulative_loop_max_separately():
    eng = engine(Machine(state="on"))
    tick(eng, 2)
    eng.runner.period.observe(0.020)  # a 20 ms period before the run starts: in the life, not in the window
    eng.runner.period.mark()  # what a run's start does (host/cranklevel/rigengine.py: the loop window of this run)
    eng.runner.period.observe(0.005)
    tick(eng, 50, dt=0.01)  # 0.5 s: the status refreshes (every 0.2 s, host/cranklevel/rigengine.py refresh_status)
    assert eng.snap["loop_ms_max"] >= 20.0 - 1e-9  # the cumulative still carries it
    assert (
        eng.snap["loop_window"]["loop_ms_max"] == 5.0 and eng.snap["loop_window"]["loops"] == 1
    )  # the ticks do not feed the period (the runner does)
