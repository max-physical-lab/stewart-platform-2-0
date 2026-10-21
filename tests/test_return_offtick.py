"""host/returner.py Return planned off the tick thread (catching/offtick.py, its ReturnOff hooks): "proc" is the round
trip alone, so a throw is Return's own bit for bit; "model" plans with the live host's timing."""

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


def _throw(target, planner):
    _, D, H, T = INCOMING[0]
    return run(case_of(D, H, T), target, "golf", seed=3, planner=planner)


def test_proc_is_the_tick_bit_for_bit(target):
    a, la = _throw(target, "tick")
    b, lb = _throw(target, "proc")
    assert a["planned"] and b["plans"] == a["plans"] and b["failed"] == a["failed"]
    assert np.array_equal(la["pos"], lb["pos"])
    assert b["late"] == 0 and b["stale"] == 0


@pytest.mark.timing  # (model applies a plan after its wall-clock round trip: a loaded box drops them late)
def test_model_plans_and_reports_its_timing(target):
    m, _ = _throw(target, "model")
    assert m["planner"] == "model" and m["plans"] > 0
    assert m["late"] + m["stale"] + m["busy"] >= 0 and m["rtt_ms_max"] > 0
