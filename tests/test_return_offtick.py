"""host/returner.py Return planned off the tick thread (catching/offtick.py, its ReturnOff hooks; the contacts' fits in
the "calls" worker, host/retlearn.py; a told launch's plan in the planner's): "proc" is the round trips alone, so a throw
is Return's own bit for bit; "model" plans with the live host's timing."""

import numpy as np
import pytest

from host.returner import target_of
from returning.bench import case_of
from returning.reach import INCOMING
from returning.trial import run, setup


@pytest.fixture(scope="module")
def target():
    _, _, ret = setup()
    return target_of(ret.cam, ret.z_b, 1000.0, 180.0)


def _throw(target, planner, inc=0, **kw):
    _, D, H, T = INCOMING[inc]
    return run(case_of(D, H, T), target, "golf", seed=3, level=(0.6, -0.4), planner=planner, **kw)


def test_proc_is_the_tick_bit_for_bit(target):
    a, la = _throw(target, "tick", throws=2)
    b, lb = _throw(target, "proc", throws=2)
    assert a["planned"] and b["plans"] == a["plans"] and b["failed"] == a["failed"]
    assert np.array_equal(la["pos"], lb["pos"])
    assert a["kappa"] == b["kappa"] and a["level"] == b["level"] and a["level"]["n"] > 0  # (learned the same, off the tick)
    assert b["late"] == 0 and b["stale"] == 0


def test_a_told_launch_is_planned_in_the_worker_as_on_the_tick(target):
    a, la = _throw(target, "tick", inc=3, told=True)
    b, lb = _throw(target, "proc", inc=3, told=True)
    assert a["early"]["commit"] and a["early"]["planned"] == b["early"]["planned"]
    assert np.array_equal(la["pos"], lb["pos"])


@pytest.mark.timing  # (model applies a plan after its wall-clock round trip: a loaded box drops them late)
def test_model_plans_and_reports_its_timing(target):
    m, _ = _throw(target, "model")
    assert m["planner"] == "model" and m["plans"] > 0
    assert m["rtt_ms_max"] > 0
