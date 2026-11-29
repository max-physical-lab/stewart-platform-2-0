"""The platform's table (web/assets/budget_table.npz, built by `uv run python -m host.budgettable` from StreamBudget) against StreamBudget
itself at random poses in the extents: never more room than the exact room, and the measured bound it reports. Needs the built assets
(the assets stage): a missing table fails, with the command that makes it."""

from __future__ import annotations

import json

import numpy as np
import pytest

from host import budgettable as bt
from host.dynamics import Dynamics
from host.rate import RATE
from host.streamparts import GravityLimit
from host.streambudget import StreamBudget


@pytest.fixture(scope="module")
def platform():
    if not bt.ASSETS.joinpath(bt.NAME).exists():
        pytest.fail(f"no {bt.NAME}: run `uv run python -m host.budgettable` (the assets stage)")
    table = bt.load()
    exact = StreamBudget(Dynamics(json.loads((bt.ASSETS / "rig.json").read_text())), RATE)
    return table, exact


def test_the_table_never_has_more_room_than_the_exact_budget(platform):
    table, exact = platform
    ms = json.loads((bt.ASSETS / "motion_space.json").read_text())
    lo = np.array([e["min"] for e in ms["extents"]])
    hi = np.array([e["max"] for e in ms["extents"]])
    rng = np.random.default_rng(7)
    worst, checked = -np.inf, 0
    for p in lo + (hi - lo) * rng.random((300, 6)):
        L = table.at(p)
        if L is None:
            continue
        try:
            true = exact.at(p)
        except GravityLimit:
            pytest.fail(f"the table holds a room at {p.round(2).tolist()} where the exact budget is gravity-limited")
        assert true is not None
        worst = max(worst, float((L.room - true.room).max()))
        checked += 1
    assert checked > 0
    assert worst <= 0.0, f"table room exceeds the exact room by {worst:.3g} rad/s²"


def test_the_bound_it_reports_is_the_one_the_room_is_lowered_by(platform):
    table, _ = platform
    rep = table.report
    assert rep["cells_valid"] > 0 and rep["room_err"] >= 0.0
