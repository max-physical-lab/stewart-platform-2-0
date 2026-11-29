"""host/budgettable.py: the table is a Budget built from any Budget (here a closed-form fake: no simulator), conservative against the exact room
at random poses, refused when its inputs moved (provenance), and the real path loads it with no simulator (test_real_no_sim_imports).
The platform's own table (StreamBudget on the built assets) is checked by tests/test_budgettable_platform.py, after the assets stage."""

from __future__ import annotations

import numpy as np
import pytest

from host import budgettable as bt
from host.streamparts import GravityLimit, Local

S = 20  # the fake's catch-up samples


class Fake:
    """Room falls with |pose| (a gravity-like limit: 3 − 2|p|); off reach past p0 = 1.9 (None); the crank-free test shape."""

    W, C = 2.0, 0.5

    def at(self, pose):
        p = np.asarray(pose, float)
        if p[0] > 1.9:
            return None
        room = 3.0 - 2.0 * np.abs(p)
        if (room <= 0).any():
            raise GravityLimit(p, np.flatnonzero(room <= 0))
        J = np.eye(6) * (1 + 0.1 * p[0])
        A = np.eye(6) * (1 + 0.1 * p[1])
        V = np.eye(6)
        y = np.linspace(0, 1, S)[:, None] * np.ones((1, 6))
        return Local(J=J, A=A, V=V, y=y, VA=V.T @ A, room=room)


def _room(p):
    return 3.0 - 2.0 * np.abs(np.asarray(p, float))


@pytest.fixture
def tables(tmp_path):
    """A table of the fake on [-1, 1]⁶ (every cell in reach) and one on [-2, 2]⁶ (corners past gravity), with their provenance."""
    inputs = []
    for name in ("rig.json", "motion_space.json"):
        f = tmp_path / name
        f.write_text("{}")
        inputs.append(f)
    prov = tmp_path / "provenance.json"
    out = {}
    for tag, lim in (("in", 1.0), ("gravity", 2.0)):
        arrays, rep = bt.build(Fake(), -lim * np.ones(6), lim * np.ones(6), n=3)
        path = tmp_path / f"{tag}.npz"
        bt.write(path, arrays, rep, Fake.W, Fake.C, 800.0, 3, inputs=inputs, prov_path=prov)
        out[tag] = (path, inputs, prov)
    return out


def _load(path, inputs, prov):
    return bt.load(path, rate=800.0, n=3, inputs=inputs, prov_path=prov)


def test_the_table_is_a_budget_with_the_fakes_speed_limits(tables):
    path, inputs, prov = tables["in"]
    t = _load(path, inputs, prov)
    assert (t.W, t.C) == (Fake.W, Fake.C)
    L = t.at(np.zeros(6))
    assert isinstance(L, Local) and L.room.shape == (6,) and L.y.shape == (S, 6)


def test_each_cell_is_conservative_against_the_exact_room(tables):
    path, inputs, prov = tables["in"]
    t = _load(path, inputs, prov)
    rng = np.random.default_rng(1)
    worst = -np.inf
    for p in rng.uniform(-1, 1, size=(400, 6)):
        L = t.at(p)
        assert L is not None
        worst = max(worst, float((L.room - _room(p)).max()))
    assert worst <= 0.0  # the table's room never exceeds the exact room


def test_the_measured_room_error_is_reported_and_lowers_the_room(tables):
    path, inputs, prov = tables["in"]
    t = _load(path, inputs, prov)
    assert t.report["cells"] == 2 ** 6 and t.report["cells_valid"] == 2 ** 6
    assert t.report["room_err"] >= 0.0 and np.isfinite(t.report["room_err"])
    assert t.report["J_rel"] >= 0.0 and t.report["A_rel"] >= 0.0 and t.report["y_abs"] >= 0.0


def test_off_the_grid_or_off_reach_gives_none(tables):
    path, inputs, prov = tables["in"]
    t = _load(path, inputs, prov)
    assert t.at(np.array([1.5, 0, 0, 0, 0, 0])) is None  # outside the grid
    off = _load(*tables["gravity"])  # its [-2, 2] box: the fake's reach ends at p0 = 1.9
    assert off.at(np.array([1.95, 0, 0, 0, 0, 0])) is None


def test_a_cell_whose_room_a_leg_cannot_hold_is_refused_as_gravity_limit():
    """The table's own refusal (the cell's least room ≤ 0 on a leg) raises GravityLimit, as StreamBudget does at such a pose."""
    arrays, rep = bt.build(Fake(), -np.ones(6), np.ones(6), n=3)
    arrays["cell_room"][:, 1] = -1.0  # leg 1 has no room in any cell
    t = bt.TableBudget(dict(arrays, W=np.array(Fake.W), C=np.array(Fake.C), report=np.array("{}")), {})
    with pytest.raises(GravityLimit, match=r"legs \[1\]"):
        t.at(np.zeros(6))


def test_a_table_whose_input_moved_is_refused(tables, tmp_path):
    path, inputs, prov = tables["in"]
    inputs[0].write_text('{"changed": 1}')  # the rig moved after the table was made
    with pytest.raises(RuntimeError, match="stale"):
        _load(path, inputs, prov)


def test_no_table_says_how_to_make_it(tmp_path):
    with pytest.raises(RuntimeError, match="host.budgettable"):
        bt.load(tmp_path / "absent.npz", rate=800.0, n=3, inputs=[], prov_path=tmp_path / "p.json")
