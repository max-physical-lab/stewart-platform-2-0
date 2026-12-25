"""evals/machines.py `learned` and evals/allowed.py: what REAL's recordings allow, and how sure that may be."""

import json

import numpy as np
import pytest

from evals import allowed, machines


@pytest.fixture
def one_machine(tmp_path, monkeypatch):
    """A file with one machine, every number at the middle of its range, leaning 1.5 deg."""
    names = ["lean_deg", *(n for n in machines.WIDE if n not in ("roll_deg", "pitch_deg")), *machines.BALL]
    got = {n: (machines.range_of(n).lo + machines.range_of(n).hi) / 2 for n in names} | {"lean_deg": 1.5}
    (tmp_path / "allowed_tennis.json").write_text(json.dumps({"names": names, "machines": [list(got.values())]}))
    monkeypatch.setattr(machines, "__file__", str(tmp_path / "machines.py"))
    machines._allowed.cache_clear()
    yield got
    machines._allowed.cache_clear()


def test_a_learned_machine_is_one_the_recordings_allow_leaning_any_way(one_machine):
    drawn = [machines.learned("tennis", seed) for seed in range(40)]
    leans = np.array([d.level for d in drawn])
    assert np.hypot(*leans.T) == pytest.approx(np.full(40, 1.5), abs=2e-3)
    assert (leans.max(0) > 1).all() and (leans.min(0) < -1).all()
    for d in drawn:
        assert {n: d.numbers[n] for n in one_machine if n != "lean_deg"} == {
            n: v for n, v in one_machine.items() if n != "lean_deg"
        }
        assert d.camera.latency == pytest.approx(one_machine["latency_ms"] / 1000)


def test_one_training_machine_in_five_is_one_no_recording_had(one_machine):
    same = [machines.training("tennis", s) == machines.learned("tennis", s) for s in range(20)]
    assert same == [s % machines.WIDE_EACH != machines.WIDE_EACH - 1 for s in range(20)]


def test_no_machine_is_both_learned_from_and_judged_on():
    rows = [{"draw": d, "test": t} for d in range(80) for t in ("G1", "H1")]
    parts = [{r["draw"] for r in p} for p in allowed.parted(rows)]
    assert [len(p) for p in parts] == [60, 10, 10] and len(set.union(*parts)) == 80


def test_a_density_too_sure_of_itself_is_widened_until_it_is_right():
    """Sets three times too narrow (a normal truth of sd 1, machines of sd 1/3) and sets that are right, in one table: one is widened threefold, one not."""
    rng = np.random.default_rng(1)
    true = rng.normal(size=(4000, 2))
    sets = rng.normal(size=(4000, 400, 2)) * [1 / 3, 1.0]
    assert allowed.widening(true, sets) == pytest.approx([3.0, 1.0], abs=0.15)


def test_a_machine_past_a_bound_comes_back_from_it():
    lo, hi = np.array([0.0]), np.array([2.0])
    got = allowed.folded(np.array([[-0.5], [0.5], [2.25], [4.5]]), lo, hi)
    assert got.ravel() == pytest.approx([0.5, 0.5, 1.75, 0.5])
