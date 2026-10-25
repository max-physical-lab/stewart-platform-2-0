"""catching/coslide.py: the plate stands toward home from the contact only as far as the certified tilt asks."""

import math

import numpy as np

from catching.coslide import STEP, aim_deg, pull
from catching.tiltcap import envelope


def _gs(goal: np.ndarray, z: float, kmax: float) -> np.ndarray:
    """g toward any push at the goal pulled in by 0, STEP, … ≤ kmax (the goal's own direction)."""
    d = float(np.hypot(*goal))
    ks = np.arange(0.0, min(kmax, d) + 1e-9, STEP)
    P = np.zeros((len(ks), 6))
    P[:, :2] = goal[None] * ((d - ks) / d)[:, None]
    P[:, 2] = z
    return envelope(P, many=True)


def test_pull_is_off_without_a_range_and_never_past_home():
    goal = np.array([90.0, 0.0])
    assert (pull(goal, 25.0, 0.0, 4.0) == goal).all()
    assert (pull(np.zeros(2), 25.0, 40.0, 4.0) == 0).all()
    out = pull(np.array([12.0, 0.0]), 25.0, 40.0, 8.0)
    assert 0.0 <= out[0] <= 12.0 and out[1] == 0.0  # (the goal's direction kept, never across home)


def test_pull_takes_the_least_pull_in_that_gives_the_need():
    z = 25.0
    for d, need in ((30.0, 4.0), (60.0, 4.0), (90.0, 6.0), (130.0, 8.0), (60.0, 8.0)):
        goal = np.array([d * math.cos(0.3), d * math.sin(0.3)])
        g = _gs(goal, z, 40.0)
        want = int(np.flatnonzero(g >= need)[0]) if (g >= need).any() else int(np.argmax(g))  # the least that gives it, else the most
        out = pull(goal, z, 40.0, need)
        assert abs((d - math.hypot(*out)) - want * STEP) < 1e-9, (d, need, d - math.hypot(*out), want * STEP)
        assert abs(out[1] * goal[0] - out[0] * goal[1]) < 1e-9  # (toward home: the direction kept)


def test_aim_deg_follows_steers_law():
    e, u = 0.7, 0.0
    # a fast contact asks little, a slow one a lot; a low hop's aim (T < T_HOME, nothing to pull in for) is the floor
    slow = aim_deg([60.0, 0.0], [-1000.0, 0.0], 1400.0, e, u)
    fast = aim_deg([60.0, 0.0], [-1000.0, 0.0], 6000.0, e, u)
    assert fast < slow <= 8.0
    assert aim_deg([60.0, 0.0], [0.0, 0.0], 0.5, e, u) == 0.5
    assert aim_deg([0.0, 0.0], [0.0, 0.0], 3000.0, e, u) == 0.5  # nothing to null: the margin only


def test_the_default_catch_pulls_in_and_plans_off_the_tick():
    """The default Catch (pull-in on, the filtered mode, the planner in its worker: catching/offtick.py proc) runs a throw whose first contact is far
    out without error, plans, and stays within the drives' limits."""
    from catching.frontier import trial
    from host.catchspec import CatchSpec

    assert CatchSpec().pull_max > 0 and CatchSpec().pull_need < 0 and CatchSpec().pull_shield  # (the worker has no shield of its own: catching/filtered.py shield_for)
    c = {"ball": "golf", "h": 1000.0, "r": 120.0, "phi": 0.0, "i": 0, "seed": 7, "de": 0.0, "mu": 1.0, "cd": 1.0, "latency": 0.02, "noise_px": 0.5,
         "level": [0.02, -0.01], "vh": 500.0, "psi": 180.0, "planner": "proc"}
    m = trial(("default", c))
    assert "error" not in m and m["plans"] > 0, m.get("error")
    assert not m["violated"]


def test_pull_room_bounds_the_pull_by_the_plate_rim():
    from catching.coslide import EDGE_PAD, plate_radius, pull_room

    R, r = plate_radius(), 21.0
    assert R == 140.0  # (rig.json platform.radius)
    assert pull_room(60.0, 60.0, r) == R - r - EDGE_PAD  # a contact under the plate's goal: the whole plate is room (> pull_max 40)
    assert pull_room(100.0, 60.0, r) == R - r - EDGE_PAD - 40.0  # 40 mm past the clamp: that much of the plate is spent
    assert pull_room(R, 20.0, r) < 0.0  # the contact is already off what the plate holds: no pull-in


def test_pull_reads_the_cap_it_is_given():
    goal = np.array([60.0, 0.0])
    assert (pull(goal, 25.0, 40.0, 4.0, cap=lambda P: np.full(len(P), 8.0)) == goal).all()  # the cap already gives the need at κ 0
    out = pull(goal, 25.0, 40.0, 4.0, cap=lambda P: np.where(P[:, 0] <= 40.0, 8.0, 0.0))
    assert abs(out[0] - 40.0) < 1e-9 and out[1] == 0.0  # the least κ whose cap gives the need: 20 mm in
