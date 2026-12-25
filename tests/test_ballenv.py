"""evals/ballenv.py: the ball-test environment — zero action is the law itself, the observation holds no truth, the residual stays in the cone."""

from __future__ import annotations

import numpy as np
import pytest

from evals import balltests as bt
from evals import machines
from evals.ballenv import AGE_CAP_S, OBS_DIM, BallEnv, _machine_vec, _observation, _off, _rail_cost


def _run(env: BallEnv, seed: int, action) -> tuple[list[np.ndarray], list[dict]]:
    """(observations, infos) of one episode at a held action."""
    obs, info = env.reset(seed=seed)
    seen, infos = [obs], [info]
    while True:
        obs, _r, terminated, truncated, info = env.step(action)
        seen.append(obs)
        infos.append(info)
        if terminated or truncated:
            return seen, infos


def test_zero_action_is_the_law_bit_for_bit():
    """The sightings of a zero-action episode are Machine.play's (evals/balltests.py), exactly, over the same window."""
    drawn = machines.measured("tennis", 3)
    _p, log, _how = bt.Machine("tennis", "tennis", "", "").play("G1", 3, drawn=drawn)
    env = BallEnv("G1", ball="tennis", truth="tennis", episode_s=3.0)
    _seen, infos = _run(env, 3, np.zeros(2))
    info = infos[-1]
    assert info["elapsed_s"] == pytest.approx(3.0, abs=0.051)
    began = log["began"]
    assert began is not None
    by = (
        info["elapsed_s"] - 0.2
    )  # sightings both sides have certainly received by the episode's end (the camera is ~25 ms late)
    mine = np.array([(s[1], s[2]) for s in info["sightings"] if s[0] <= by])
    theirs = np.array(
        [(f.xy[0], f.xy[1]) for f in log["frames"] if f.xy is not None and 0 <= f.t - log["t0"] - began <= by + 1e-9]
    )
    assert mine.shape == theirs.shape and len(mine) > 0
    np.testing.assert_array_equal(mine, theirs)  # bit for bit: the same trajectory, not a near one


def test_same_seed_same_episode_on_a_wide_machine():
    """One seed, twice: same observations and privileged state; the draw is the wide one (its ball's numbers are in the row)."""
    env = BallEnv("G1", ball="tennis", truth="tennis", draw=machines.wide, episode_s=2.0)
    first, infos_a = _run(env, 5, np.zeros(2))
    second, infos_b = _run(env, 5, np.zeros(2))
    info_a, info_b = infos_a[-1], infos_b[-1]
    assert len(first) == len(second) > 10
    for a, b in zip(first, second, strict=True):
        np.testing.assert_array_equal(a, b)
    np.testing.assert_array_equal(info_a["privileged"], info_b["privileged"])
    assert "k" in info_a["drawn"]  # a wide machine's ball numbers: drawn together, by name


def test_residual_is_clipped_and_the_cone_still_binds():
    """An action past the bounds is the bounded one; every asked tilt stays inside the cone the law was certified with."""
    env = BallEnv("G1", ball="tennis", episode_s=2.0)
    _seen, clipped = _run(env, 4, np.array([5.0, -5.0]))
    _seen, bounded = _run(env, 4, np.array([1.0, -1.0]))
    last_a, last_b = clipped[-1], bounded[-1]
    np.testing.assert_array_equal(
        np.array([(s[1], s[2]) for s in last_a["sightings"]]), np.array([(s[1], s[2]) for s in last_b["sightings"]])
    )
    for info in bounded:
        assert np.hypot(*info["asked_tilt_deg"]) <= info["cone_deg"] + 1e-6
        terms = info["reward_terms"]
        assert terms["off_mm"] >= 0 and terms["shake_deg_s"] >= 0 and terms["rail"] in (0, 1)
        # this held action drives the ball to the rail: the charge is the episode's seconds still to go, else nothing
        assert (
            terms["rail_s"] == pytest.approx(max(0.0, 2.0 - info["elapsed_s"]))
            if terms["rail"]
            else terms["rail_s"] == 0.0
        )


def test_observation_holds_no_truth():
    """The observation is a function of host-known history only: same sightings, tilt, goal and time — same observation, whatever the truth and machine."""
    sightings = [(0.0, 1.0, 2.0), (0.04, 3.0, 4.0)]
    tilts = [(0.5, -0.5)]
    goal = (10.0, -20.0)
    a = _observation(0.05, sightings, tilts, goal, 24.0, np.zeros(2))
    b = _observation(0.05, sightings, tilts, goal, 24.0, np.zeros(2))
    np.testing.assert_array_equal(a, b)
    assert a.shape == (OBS_DIM,) and a.dtype == np.float32
    assert a[30:32].tolist() == [0.5, -0.5]  # the asked tilt, oldest padded forward
    assert a[2] == AGE_CAP_S  # nothing seen yet there: as old as the cap reads
    same_machine = _machine_vec(machines.measured("tennis", 1))
    priv_a = np.concatenate([np.zeros(7), same_machine])
    priv_b = np.concatenate([np.ones(7), same_machine])
    assert not np.array_equal(priv_a, priv_b)  # changing only the true state moves only the privileged vector
    priv_c = np.concatenate([np.zeros(7), _machine_vec(machines.wide("tennis", 1))])
    assert not np.array_equal(priv_a, priv_c)  # and changing only the machine likewise


def test_off_and_rail_from_sightings():
    """The reward's distance is the sightings' own, and a crossing of the rail (host/base/tracking.py) is one contact."""
    sightings = [
        (0.0, 0.0, 0.0, 0.0, 0.0),
        (0.1, 3.0, 4.0, 0.0, 0.0),
        (0.2, 121.0, 0.0, 0.0, 0.0),
        (0.3, 122.0, 0.0, 0.0, 0.0),
        (0.4, 3.0, 0.0, 3.0, 0.0),
    ]
    mean, contacts = _off(sightings, 0.0, 0.2)
    assert mean == pytest.approx((5.0 + 121.0) / 2)
    assert contacts == 1
    same, _c = _off(sightings, 0.3, 0.4)
    assert same == pytest.approx(0.0)
    assert _rail_cost(6.0, 2.5) == pytest.approx(3.5)  # a rail at 2.5 s of a 6 s episode charges the 3.5 s still to go
    assert _rail_cost(6.0, 6.5) == 0.0


def test_misuse_is_refused_before_anything_runs():
    env = BallEnv("G1", episode_s=2.0)
    with pytest.raises(RuntimeError):
        env.step(np.zeros(2))
    with pytest.raises(ValueError):
        env.reset(seed=-1)
    with pytest.raises(ValueError):
        BallEnv("G1", episode_s=99.0).reset(seed=0)  # longer than the program: refused, nothing run
    with pytest.raises(ValueError):
        BallEnv("G9").reset(seed=0)  # no such test
