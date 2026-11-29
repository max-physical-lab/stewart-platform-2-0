"""X68: the bound the stream's room is held to (host/accel_bound.py) and the stream budget's real room is under it."""

from __future__ import annotations

import numpy as np

from host.accel_bound import A_FAIL_OBS, A_LIM, A_MOTOR_BOUND, clamp_room


def test_the_governing_bound_is_the_observed_failure_under_the_motor_bound():
    assert A_LIM == min(A_MOTOR_BOUND, A_FAIL_OBS) == 70833.0


def test_clamp_room_caps_a_motor_room_at_the_crank_bound_and_leaves_a_small_one():
    ratio = 16.0
    cap = np.radians(A_LIM) * ratio  # motor rad/s² that is A_LIM at the crank
    big = clamp_room(np.array([1e6, 2e6]), ratio)
    assert np.allclose(big, cap)
    small = np.array([1000.0, cap * 0.5])
    assert np.allclose(clamp_room(small, ratio), small)


def test_the_real_stream_room_is_under_the_bound_so_the_clamp_changes_nothing(rig_json, monkeypatch):
    """The stream budget's per-leg room at home is under the crank bound: with the clamp off, the room is the same."""
    from host import streambudget
    from host.dynamics import Dynamics

    budget = streambudget.StreamBudget(Dynamics(rig_json), 800.0)
    on = budget.at(np.zeros(6))
    assert on is not None, "home is inside the reach boundary"
    clamped = on.room  # motor rad/s² per leg, the clamp on
    monkeypatch.setattr(streambudget, "clamp_room", lambda room, ratio: room)
    off = budget.at(np.zeros(6))
    assert off is not None
    raw = off.room
    assert np.array_equal(clamped, raw)
    crank_deg2 = np.degrees(raw / budget.dyn.drive["ratio"])
    assert (crank_deg2 < A_LIM).all(), crank_deg2
