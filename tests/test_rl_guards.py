"""rl/: the guards that keep runs, levels and labels apart (resume, evaluation split, the shield's charge)."""

import json
from pathlib import Path

import numpy as np
import pytest

from rl.disturb import draw
from rl.dr import DRSpec
from rl.env import PoseEnv
from rl.frontier import EVAL_PER_CELL, evalset
from rl.reward import TERMS
from rl.run import Run
from rl.teacher import Fixed, Teacher
from rl.train import train_pool

LAW = json.loads((Path(__file__).parent / "rl_law.json").read_text())


def _bank(n=4000, seed=0):
    rng = np.random.default_rng(seed)
    lv = draw(rng, n, 0.5)
    return lv, rng.uniform(-30, 120, n)


def test_evalset_is_nested():
    """A profile's in-training evaluation (per_cell ≤ EVAL_PER_CELL) is inside the benchmark's set."""
    lv, mc = _bank()
    big = set(evalset(lv, mc, EVAL_PER_CELL, np.random.default_rng(7)).tolist())
    for k in (2, 4, 6):
        assert set(evalset(lv, mc, k, np.random.default_rng(7)).tolist()) <= big


def test_the_training_pool_avoids_the_benchmark_and_an_open_upper_bound_is_open():
    lv, mc = _bank()
    bench = evalset(lv, mc, EVAL_PER_CELL, np.random.default_rng(7))
    pool = train_pool(lv, mc)
    assert not set(pool.tolist()) & set(bench.tolist()) and len(pool) + len(bench) == len(lv)
    hi = train_pool(lv, mc, [40.0, None])  # benign only: [40, ∞), not [40, −∞)
    assert len(hi) and (mc[hi] >= 40).all() and len(hi) == int((mc[pool] >= 40).sum())
    with pytest.raises(ValueError):
        train_pool(lv, mc, [500.0, None])


def test_teacher_state_refuses_another_bank():
    lv, mc = _bank(200)
    m = np.c_[mc, mc]
    a = Teacher(lv, m, 140.0, key="bank-a")
    a.sample(32)
    st = a.state()
    Teacher(lv, m, 140.0, key="bank-a").load(st)
    with pytest.raises(RuntimeError):
        Teacher(lv, m, 140.0, key="bank-b").load(st)
    with pytest.raises(RuntimeError):
        Teacher(lv.take(np.arange(150)), m[:150], 140.0, key="bank-a").load(st)


def test_run_resume_refuses_other_stamps(tmp_path):
    Run(tmp_path / "r", {"x": 1}, {"law": "L1", "bank": "B1"})
    Run(tmp_path / "r", None, {"law": "L1", "bank": "B1"})  # the same: a resume
    with pytest.raises(RuntimeError):
        Run(tmp_path / "r", None, {"law": "L1", "bank": "B2"})


def test_expo_is_not_a_shield_cut():
    """An action inside the box costs no shield, whatever its expo curve."""
    e = PoseEnv(num_envs=4, law=LAW, dr=DRSpec(on=False), seed=0, teacher=Fixed(0.0), expo=2.0)
    e.reset(seed=0)
    rng = np.random.default_rng(0)
    for _ in range(10):
        e.step(rng.uniform(-0.3, 0.3, (4, 6)))
    assert e.terms[TERMS.index("shield")] == 0.0
