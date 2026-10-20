"""catching/compare.py: a trial counts once however many runs hold it; the CIs are the stated ones."""

import json

import numpy as np

from catching.compare import load, paired, wilson


def _trial(i: int, lost: bool, seed: int = 7) -> dict:
    return {"ball": "golf", "h": 300.0, "r": 0.0, "phi": 0.0, "i": i, "seed": seed + i, "lost": lost}


def _run(path, name: str, trials: list) -> None:
    path.mkdir(parents=True, exist_ok=True)
    (path / f"frontier-{name}.json").write_text(json.dumps({"trials": trials}))


def test_the_same_variant_in_two_runs_is_loaded_once(tmp_path):
    ts = [_trial(i, i % 2 == 0) for i in range(8)]
    _run(tmp_path / "a", "today", ts)
    _run(tmp_path / "b", "today", ts)  # another commit's directory, the same draws
    assert len(load([tmp_path / "a", tmp_path / "b"])["today"]) == 8


def test_more_draws_add_and_shards_merge(tmp_path):
    _run(tmp_path / "a", "today", [_trial(i, False) for i in range(4)])
    _run(tmp_path / "b", "today", [_trial(i, False, seed=100) for i in range(4)])  # --seed 1: new draws
    (tmp_path / "c").mkdir()
    (tmp_path / "c" / "frontier-steer25.1of2.json").write_text(json.dumps({"trials": [_trial(0, True)]}))
    runs = load([tmp_path / "a", tmp_path / "b", tmp_path / "c"])
    assert len(runs["today"]) == 8 and len(runs["steer25"]) == 1


def test_wilson_and_the_paired_gain():
    lo, hi = wilson(192, 432)
    assert abs(lo - 0.398) < 1e-3 and abs(hi - 0.492) < 1e-3
    a = [_trial(i, i < 6) for i in range(10)]  # 4 caught
    b = [_trial(i, i < 2) for i in range(10)]  # 8 caught, the same 4 among them
    g = paired(a, b, np.random.default_rng(0))
    assert g["n"] == 10 and g["won"] == 4 and g["lost"] == 0 and abs(g["gain"] - 0.4) < 1e-12
