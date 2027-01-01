"""evals/ballenv.py: the ball-test environment — zero action is the law itself, the observation holds no truth, the residual stays in the cone."""

from __future__ import annotations

import numpy as np
import pytest

from control.balltests import program as ball_program
from evals import balltests as bt
from evals import machines
from evals.ballenv import (
    AGE_CAP_S,
    DECISION_S,
    OBS_DIM,
    BallEnv,
    _machine_vec,
    _observation,
    _off,
    _privileged_names,
    _rail_cost,
)
from host.base.rate import HOST_HZ
from hw.ballsample import Range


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


@pytest.mark.parametrize("dec_ticks", [round(DECISION_S * HOST_HZ), 1])
def test_zero_action_is_the_law_bit_for_bit(dec_ticks):
    """The sightings of a zero-action episode are Machine.play's (evals/balltests.py), exactly, over the same window."""
    drawn = machines.measured("tennis", 3)
    _p, log, _how = bt.Machine("tennis", "tennis", "", "").play("G1", 3, drawn=drawn)
    env = BallEnv(
        "G1", ball="tennis", truth="tennis", draw=machines.measured, episode_s=3.0, decision_s=dec_ticks / HOST_HZ
    )
    _seen, infos = _run(env, 3, np.zeros(2))
    times = np.array([i["elapsed_s"] for i in infos])
    assert times[0] == 0
    np.testing.assert_array_equal(np.rint(times * HOST_HZ), np.arange(len(times)) * dec_ticks)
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


def test_same_seed_same_episode_on_the_default_training_machine():
    """Default draw is machines.training: seed 0 a learned machine, seed 4 (one in five) a wide one; both run, and one seed twice is the same episode."""
    env = BallEnv("G1", ball="tennis", truth="tennis", episode_s=2.0)
    first, infos_a = _run(env, 0, np.zeros(2))
    second, infos_b = _run(env, 0, np.zeros(2))
    info_a, info_b = infos_a[-1], infos_b[-1]
    assert len(first) == len(second) > 10
    for a, b in zip(first, second, strict=True):
        np.testing.assert_array_equal(a, b)
    np.testing.assert_array_equal(info_a["privileged"], info_b["privileged"])
    assert "k" in info_a["drawn"]  # a learned machine's ball numbers: drawn together, by name
    learned = machines.learned("tennis", 0)
    assert info_a["drawn"] == {**learned.numbers, "ball": learned.ball}
    _seen, infos_w = _run(env, 4, np.zeros(2))
    wide = machines.wide("tennis", 4)
    assert infos_w[-1]["drawn"] == {**wide.numbers, "ball": wide.ball}


def test_residual_is_clipped_and_the_cone_still_binds():
    """An action past the bounds is the bounded one; every asked tilt stays inside the cone the law was certified with."""
    env = BallEnv("G1", ball="tennis", draw=machines.measured, episode_s=2.0)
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


def test_observation_holds_no_truth(monkeypatch):
    """The observation is a function of host-known history only: same sightings, tilt, goals, wanted tilt and time — same observation, whatever the truth
    and machine. The privileged machine vector is every drawn number scaled by its range (a log range by its logarithm), with a flag where a draw has
    no such number; a number added to machines.py joins it by itself."""
    sightings = [(0.0, 1.0, 2.0), (0.04, 3.0, 4.0)]
    tilts = [(0.5, -0.5)]
    goals = [(10.0, -20.0), (11.0, -21.0), (12.0, -22.0), (13.0, -23.0)]
    want = (1.5, -2.5)
    a = _observation(0.05, sightings, tilts, goals, want, 24.0, np.zeros(2))
    b = _observation(0.05, sightings, tilts, goals, want, 24.0, np.zeros(2))
    np.testing.assert_array_equal(a, b)
    assert a.shape == (OBS_DIM,) and a.dtype == np.float32
    assert a[30:32].tolist() == [0.5, -0.5]  # the asked tilt, oldest padded forward
    assert a[2] == AGE_CAP_S  # nothing seen yet there: as old as the cap reads
    assert a[50:58].reshape(4, 2).tolist() == [list(g) for g in goals]  # the goal, then 0.1, 0.2, 0.4 s ahead
    assert a[58:60].tolist() == list(want)  # the tilt the law wants, before the residual
    same_machine = _machine_vec(machines.measured("tennis", 1))
    priv_a = np.concatenate([np.zeros(7), same_machine])
    priv_b = np.concatenate([np.ones(7), same_machine])
    assert not np.array_equal(priv_a, priv_b)  # changing only the true state moves only the privileged vector
    priv_c = np.concatenate([np.zeros(7), _machine_vec(machines.wide("tennis", 1))])
    assert not np.array_equal(priv_a, priv_c)  # and changing only the machine likewise
    names = _privileged_names()
    wide = machines.wide("tennis", 1)
    at_top = wide._replace(
        numbers={
            **wide.numbers,
            "heavy_mm": machines.range_of("heavy_mm").hi,
            "sight_mm": machines.range_of("sight_mm").hi,
            "side": 1.0,  # sqrt(0.4*2.5): the middle of its log range
            "lean_roll_deg": machines.range_of("lean_deg").hi,
            "lean_pitch_deg": 0.0,
        }
    )
    vec = _machine_vec(at_top)
    assert (
        vec[names.index("heavy_mm")] == 1.0 and vec[names.index("sight_mm")] == 1.0
    )  # the heavy side and the sight error, at their top
    assert vec[names.index("side")] == pytest.approx(0.0)  # a log range scaled by its logarithm
    assert vec[names.index("lean_deg")] == 1.0  # the lean's parts as their size
    measured = _machine_vec(machines.measured("tennis", 1))  # a measured draw has no ball numbers
    assert measured[names.index("heavy_mm")] == 0.0 and measured[len(names) + names.index("heavy_mm")] == 0.0
    assert vec[len(names) + names.index("heavy_mm")] == 1.0
    monkeypatch.setitem(machines.WIDE, "probe_mm", Range(2.0, 4.0, "a number added to machines.py"))
    probed = wide._replace(numbers={**wide.numbers, "probe_mm": 4.0})
    joined = _privileged_names()
    assert joined == tuple(sorted({*names, "probe_mm"}))  # it appears by itself, no list kept here
    assert _machine_vec(probed)[joined.index("probe_mm")] == 1.0


def test_off_and_rail_from_sightings():
    """The reward's distance is the sightings' own, and a crossing of the rail (host/base/ballscore.py) is one contact."""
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


def test_goal_preview_is_the_paths_course_and_tells_no_untold_step():
    """0.1/0.2/0.4 s ahead the observation holds Balancer.goal: on F1 the path's own points, told whole at the start; on G1 just before 4.0 s the target
    told, not the step told at 4.0 s. The wanted tilt rides along: the law's, at each decision."""
    path = ball_program("F1", 0).path
    assert path is not None
    env = BallEnv("F1", ball="tennis", truth="tennis", draw=machines.measured, episode_s=2.0)
    seen, infos = _run(env, 0, np.zeros(2))
    for obs, info in zip(seen, infos, strict=True):
        rel = float(obs[60])
        np.testing.assert_allclose(obs[50:52], path.at(rel)[0], atol=0.05)
        for lead, ahead in zip((0.1, 0.2, 0.4), obs[52:58].reshape(3, 2), strict=True):
            np.testing.assert_allclose(ahead, path.at(rel + lead)[0], atol=0.05)
        np.testing.assert_allclose(obs[58:60], info["want_tilt_deg"], atol=1e-5)
    assert any(
        np.hypot(*info["want_tilt_deg"]) > 0.01 for info in infos
    )  # the law wants a tilt on a moving path, not zeros
    env = BallEnv("G1", ball="tennis", truth="tennis", draw=machines.measured, episode_s=4.5)
    seen, infos = _run(env, 0, np.zeros(2))
    before = [
        (o, i) for o, i in zip(seen, infos, strict=True) if 3.6 < o[60] < 4.0
    ]  # 0.4 s ahead crosses the 4.0 s step
    assert len(before) > 0
    nxt = ball_program("G1", 0).targets[1][1:]
    assert tuple(nxt) != tuple(ball_program("G1", 0).targets[0][1:])
    for obs, _info in before:
        np.testing.assert_array_equal(
            obs[52:58].reshape(3, 2), np.tile(obs[50:52], (3, 1))
        )  # the target told, repeated
        assert not np.allclose(obs[50:52], nxt)  # the untold step is not in it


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
