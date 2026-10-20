"""catching/trial.py run leaves the collector as the caller had it: tickwarm's freeze of each setup undone (a pool
worker running many trials would keep every trial's plant and cycles frozen otherwise), the off-tick modes'
disabled collection restored, also when the run raises."""

import gc

import pytest

from catching.trial import run

CASE = {"xy": [0.0, 0.0], "height": 30.0}


def test_runs_leave_nothing_frozen_and_the_collector_as_it_was():
    counts = []
    for planner, enabled in (("tick", True), ("proc", True), ("tick", False)):
        (gc.enable if enabled else gc.disable)()
        try:
            run(CASE, duration=0.05, planner=planner)
            counts.append(gc.get_freeze_count())
            assert gc.isenabled() is enabled
        finally:
            gc.enable()
    assert counts == [0, 0, 0]


def test_a_run_that_raises_restores_it_too():
    def boom(*_):
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        run(CASE, duration=0.05, planner="proc", on_step=boom)
    assert gc.get_freeze_count() == 0 and gc.isenabled()
