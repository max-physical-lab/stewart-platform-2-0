"""host/rallier.py Rally planned off the tick thread (catching/offtick.py, Return's hooks; the planners kept the tick
thread's, the fallback counted back): "proc" is the round trips alone, so a rally is the tick's own bit for bit."""

import numpy as np

from balance.wall import Wall
from rally.orbit import Setup
from rally.trial import run

SETUP = Setup(Wall(distance=0.3, azimuth=270.0), 0.8)


def test_proc_is_the_tick_bit_for_bit():
    a, la = run(SETUP, seed=3, level=(0.04, -0.03), max_hits=3, record=True)
    b, lb = run(SETUP, seed=3, level=(0.04, -0.03), max_hits=3, record=True, planner="proc")
    assert a["hits"] == b["hits"] == 3 and a["plans"] == b["plans"] and a["failed"] == b["failed"]
    assert la is not None and lb is not None
    assert np.array_equal(la["ball"], lb["ball"]) and np.array_equal(la["joints"], lb["joints"])
    assert a["ew_hat"] == b["ew_hat"] and a["kappa"] == b["kappa"]  # (learned the same, off the tick)
    assert b["late"] == 0 and b["stale"] == 0
    assert a["locked"] == b["locked"]  # (the orbit lock, rally/plan.py: counted in the worker, sent back)
