"""The error ball's states batched (space/tracked_platform.py solve_ball, ball_states)
are solve_many's and pose_state's bit for bit: the batched IK keeps every
state's solve, its residuals are space/reach.py's, and numpy's stacked
matmul and einsum sum each 3×3 as the 2-D ones (a numpy that stopped doing
so would change the motion space in its last bits, unannounced: SEARCH in
space/space.py). The screened probe (space/nbscreen.py) gives the Python
chain's verdicts. Needs the built assets (`npm run assets`)."""

from typing import TypedDict

import numpy as np
import pytest

from space import nbgeom as nb
from space import nbscreen, reach
from space.collide import Collider
from space.drift import Drift
from space.error import ERR, states
from space.limits import Limits
from space.tracked_platform import Platform
from space.scene import load_scene
from space.space import Space

POSES = [
    [0, 0, 0, 0, 0, 0],
    [10, -5, 20, 3, -4, 8],
    [0, 0, 30, -12, 6, 0],
    [-40, 25, -10, 5, 2, -15],
    [0, -43.0, 0, 0, 0, 0],
    [30, 30, 45, 0, 8, 25],
]


class World(TypedDict):
    C: Collider
    space: Space


@pytest.fixture(scope="module")
def tw(joint_limits_json) -> World:
    scene = load_scene()
    C = Collider(scene)
    limits = Limits(joint_limits_json, scene.rig, scene.catalog)
    return {"C": C, "space": Space(scene.rig, C, limits, err=ERR)}


def _at(tw: World, pose) -> Platform:
    P = tw["space"].platform()
    assert tw["space"].segment(P, pose, meshes=False)["stop"] is None, pose
    return P


@pytest.mark.parametrize("pose", POSES)
def test_the_batched_ball_is_solve_many_and_pose_state_bit_for_bit(tw, pose):
    C = tw["C"]
    P = _at(tw, pose)
    X, s0 = states(P.last(), P.center, ERR), P.save()
    ball, many = P.solve_ball(X), P.solve_many(X)
    assert ball.fail is None and all(r.ok for r in many)
    assert np.array_equal(P.save()[0], s0[0]) and np.array_equal(P.save()[1], s0[1])  # the state as it was
    for n, r in enumerate(many):
        assert (
            np.array_equal(ball.q[n], r.q)
            and np.array_equal(ball.Tp[0][n], r.Tp[0])
            and np.array_equal(ball.Tp[1][n], r.Tp[1])
        )
    assert np.array_equal(ball.res, reach.residuals(P, X))  # the solve's residuals are reach's (error.py slack)
    R, t = C.placement.ball_states(ball)
    for n, r in enumerate(many):
        st = C.placement.pose_state(r)
        assert np.array_equal(R[n], st.R) and np.array_equal(t[n], st.t), n
    st = C.placement.pose_state(P.solve(P.last()))
    D0, D1 = Drift(C), Drift(C)
    ratio = np.linspace(0.05, 0.3, 36).reshape(6, 6)  # per body (space/error.py ratios), the plate's 0.01
    sts = [C.placement.pose_state(r) for r in many]
    D0.at_ball(st, np.stack([s.R for s in sts]), np.stack([s.t for s in sts]), ratio, 0.01)
    D1.at_ball(st, R, t, ratio, 0.01)
    assert np.array_equal(D0.R, D1.R) and np.array_equal(D0.t, D1.t) and np.array_equal(D0.pad, D1.pad)
    slot = C.slot  # the gather's copy is the numpy expression it replaced
    assert np.array_equal(D1.R, np.concatenate([st.R[slot][None], R[:, slot]])) and np.array_equal(
        D1.t, np.concatenate([st.t[slot][None], t[:, slot]])
    )
    f, g, h = np.empty((len(D1.R), 3)), np.empty((6, 3)), np.empty((6, 3))
    for p in range(len(D1.pad)):  # each part on its own (nbgeom.pads shares a body's spin among its parts)
        Rp, tp = np.ascontiguousarray(D1.R[:, p]), np.ascontiguousarray(D1.t[:, p])
        sw = nb.spin(Rp, f, g, h, D1.rr[p])
        assert nb.carry(Rp, tp, D1.c_whole[p], D1.r_whole[p], sw, f, g, h, D1.rr[p]) == D1.pad[p], p


def test_walked_and_failing_balls_are_solve_many_s(tw):
    """Out toward −y from zero every state subdivides (a walk: solve_many's
    Report, placed by pose_state), then the ball leaves the IK: the first
    state that fails is solve_many's first, with its legs and jump."""
    C, P = tw["C"], tw["space"].platform()
    walked = failed = 0
    for y in np.arange(-60, -200, -10.0):
        X = states(np.array([0, y, 0, 0, 0, 0]), P.center, ERR)
        many, ball = P.solve_many(X), P.solve_ball(X)
        bad = [n for n, r in enumerate(many) if not r.ok]
        if bad:
            n, legs_ok, jump = ball.fail
            assert n == bad[0] and np.array_equal(legs_ok, many[n].legs_ok) and np.array_equal(jump, many[n].jump)
            failed += 1
            continue
        assert ball.fail is None
        walked += bool(P._bad(P._attempt(X, P.qs, P.branches)[1]).any())  # states the batch left to a walk
        R, t = C.placement.ball_states(ball)
        for n, r in enumerate(many):
            st = C.placement.pose_state(r)
            assert np.array_equal(ball.q[n], r.q) and np.array_equal(ball.Tp[0][n], r.Tp[0]), (y, n)
            assert np.array_equal(R[n], st.R) and np.array_equal(t[n], st.t), (y, n)
    assert walked and failed


def test_the_screen_s_gap_is_the_slab_s_first_value(tw: World):
    C = tw["C"]
    D = Drift(C)
    rng = np.random.default_rng(5)
    P = _at(tw, POSES[1])
    st = C.placement.pose_state(P.solve(P.last()))
    ball = P.solve_ball(states(P.last(), P.center, ERR))
    D.at_ball(st, *C.placement.ball_states(ball), np.full((6, 6), 0.2), 0.01)
    for n in rng.choice(len(C.pairs), 200, replace=False):
        i, k = C.I[n], C.K[n]
        R, t = D.rel(i, k)
        ax = rng.normal(size=3)
        ax /= np.linalg.norm(ax)
        assert (
            nbscreen.gap(D.H, D.off, i, k, ax, R[0], t[0], np.empty(3)) == nb.slab(D.H, D.off, i, k, ax, R, t, 0.2)[0]
        )


def test_the_solves_residuals_are_reachs_where_legs_fail_too(tw):
    """Poses out to where legs leave their reach (−inf past the first
    residual that fails): the attempt's res is reach.residuals', bit for bit."""
    P, rng = _at(tw, POSES[1]), np.random.default_rng(5)
    poses = P.last() + rng.normal(0, 1, (400, 6)) * [60, 60, 60, 25, 25, 40]
    res, want = P._attempt(poses, P.qs, P.branches)[1]["res"], reach.residuals(P, poses)
    assert np.array_equal(res, want)
    assert (want == -np.inf).any() and (want[..., 0] < 0).any() and np.isfinite(want).all(-1).any()  # every way taken
