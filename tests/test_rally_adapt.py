"""The rally filter's adaptive prior and its plumbing (docs/rally.md §4.8; split from test_rally_robust.py): the snap a
sequential test that adopts a turn short of the face only when the frames after it say so, the NIS lift a maneuver only
on a second exceedance in a row (one alone weighs the frame down), the far/near weighing, a singular S traced not
raised; set_tilt turning once; the plan's estimate skipping the learners; a clamped strike not learned from."""

import json

import numpy as np
import pytest

from balance.ball import BALLS
from balance.camera import Camera
from balance.wall import Wall
from catching.machine import ASSETS
from catching.offwire import Est
from host import camtilt
from host.wallearn import Noise
from host.wallflight import WallFlight
from rally.orbit import Setup
from returning.nbfly import coeffs, track

BALL = BALLS["tennis"]

@pytest.fixture(scope="module")
def cam():
    return Camera(json.loads((ASSETS / "rig.json").read_text()))


def _filter(cam):
    setup = Setup(Wall(distance=0.3, azimuth=270.0), 0.8)
    f = WallFlight(cam, BALL, lambda t: (-np.inf, 0.0), wall=setup.wall, center=cam.center)
    f.adapt = True
    return f


def _approach(f, turn: float, outlier: int | None = None, frames: int = 40):
    """Frames (exact; R σ 8 mm, the along-ray's share on the normal near the wall) of a ball closing on the face at
    0.83 m/s along its normal (az 270: +y) that turns `turn` mm short of the face the filter believes (through the
    filter's own map), frame `outlier` 3.5σ back toward the room; the filter started on the truth 100 mm off -> the
    truth's turn time."""
    cd, cl = coeffs(BALL)
    n, plane = f.nw, f.d + f.r + turn
    x = np.array([0.0, plane + 100.0, 900.0, 50.0, -830.0, 600.0])
    f.x, f.P, f.t, f.seen, f.n, f.n_flight = x.copy(), np.diag([9.0] * 3 + [900.0] * 3), 0.0, 0.0, 10, 10
    t_turn, dt = None, 1 / 120
    for k in range(1, frames + 1):
        for _ in range(10):  # (the truth in 10 steps a frame, its turn where it meets the plane)
            x = track(x[:3] * 1e-3, x[3:] * 1e-3, np.zeros(3), cd, cl, dt / 10, 1)[-1] * 1e3
            if t_turn is None and n @ x[:3] <= plane:
                x, _, _ = f._bounce(x, np.eye(6), move=False)
                t_turn = k * dt
        z = x[:3] + (28.0 * n if k == outlier else 0.0)
        f._apply_point(k * dt, z, np.eye(3) * 64.0)
    return t_turn


def test_snap_adopts_a_turn_short_of_the_face_after_the_frames_say_so(cam):
    f = _filter(cam)
    t_turn = _approach(f, turn=25.0)
    assert f.snapped == 1 and f.walls == 1 and f.proposed >= 1 and f.wall_at is not None and t_turn is not None
    assert f.x is not None and abs(f.wall_at[0] - t_turn) < 0.02 and f.x[4] > 0  # (the crossing kept where it was proposed)


def test_snap_drops_a_noise_frame_and_the_ball_crosses_where_it_turns(cam):
    f = _filter(cam)
    t_turn = _approach(f, turn=0.0, outlier=10)  # (the outlier 20 mm before the face: a proposal)
    assert f.proposed >= 1 and f.snapped == 0 and f.walls == 1  # (the crossing's, not the snap's)
    assert f.wall_at is not None and t_turn is not None and abs(f.wall_at[0] - t_turn) < 0.01


def test_a_slow_ball_by_the_face_is_not_proposed(cam):
    f = _filter(cam)
    f.x = np.array([cam.center[0], f.d + f.r + 20.0, 900.0, 0.0, -50.0, 0.0])
    f.P, f.t, f.n_flight = np.eye(6), 1.0, 10
    f._snap(f.x[:3] + [0.0, 30.0, 0.0], np.eye(3))
    assert f._cand is None and f.proposed == 0


def test_nis_lift_weigh_and_its_guard(cam):
    f = _filter(cam)
    f.x, f.P, f.t, f.n_flight, f.n = np.array([0.0, 0.0, 600.0, 0.0, 0.0, -3000.0]), np.eye(6) * 4.0, 1.0, 8, 8
    Rm = np.eye(3)
    P0 = f.P.copy()
    f._prior(f.x[:3] + [40.0, 0.0, 0.0], Rm)  # 8 frames after a restart: the prior the suspect, P × 10 at once
    assert f.inflated == 1 and f.deweighted == 0 and np.allclose(f.P, 10 * P0)
    f.P, f.over, f.inflated, f.n_flight, f.n = P0.copy(), 0, 0, 20, 20  # a settled prior: one frame alone is weighed
    f._prior(f.x[:3] + [1.0, 0.0, 0.0], Rm)
    assert f.inflated == 0 and np.array_equal(f.P, P0)
    z1 = f.x[:3] + [40.0, 0.0, 0.0]
    R1 = f._prior(z1, Rm)  # NIS 320 once: the frame's weight cut (its weighed R × 10, the cap), P kept
    assert f.inflated == 0 and f.deweighted == 1 and np.allclose(R1, 10 * f._weigh(z1, Rm)) and np.array_equal(f.P, P0)
    f._prior(f.x[:3] + [40.0, 0.0, 0.0], Rm)  # twice in a row: a maneuver, P × 10
    assert f.inflated == 1 and np.allclose(f.P, 10 * P0)
    f._prior(f.x[:3] + [1.0, 0.0, 0.0], Rm)
    assert f.over == 0
    z = f.x[:3] + np.array([0.0, 0.0, -100.0])  # a frame read 100 mm nearer the camera than predicted
    D, Dp = np.linalg.norm(z - cam.eye), np.linalg.norm(f.x[:3] - cam.eye)
    d = (z - cam.eye) / D
    W = f._weigh(z, np.eye(3))
    assert d @ W @ d == pytest.approx((Dp / D) ** 4) and np.trace(W) - d @ W @ d == pytest.approx(2 * (Dp / D) ** 2)
    f.P, f.over = np.zeros((6, 6)), 0
    f.noise = None
    f._prior(f.x[:3] + [40.0, 0.0, 0.0], np.zeros((3, 3)))  # (a singular S: traced, not raised)
    assert f.faults and "nis" in f.faults[-1][1]


def test_set_tilt_turns_once_and_the_plans_estimate_skips_the_learners(cam):
    f = _filter(cam)
    turns = []
    f.on_turn = turns.append
    f.x, f.P, f.t = np.array([0.0, 0.0, 600.0, 0.0, 0.0, -3000.0]), np.eye(6), 1.0
    f.set_tilt(np.zeros(3))
    assert not turns
    f.set_tilt(np.radians([0.5, 0.0, 0.0]))
    f.set_tilt(np.radians([0.5, 0.0, 0.0]))
    assert len(turns) == 1
    assert camtilt.significant([0.01, 0.0], np.eye(2) * 1e-6) and not camtilt.significant([1e-4, 0.0], np.eye(2) * 1e-6)
    f.noise = Noise((0.6, 0.6))
    state = Est(f, 1.0).state
    assert state is not None
    for k in ("on_turn", "noise", "tl", "_raw", "faults", "cam", "surface"):
        assert k not in state, k
    assert "tilt" in state and "spin" in state


def test_a_strike_the_host_could_not_reach_is_clamped_and_not_learned_from(cam):
    import copy

    from host.rallier import Rally
    from tests.test_rally_host import SETUP, _strike

    r = Rally(BALL, cam, SETUP)
    r.paths = r._rest(0.0, 0.0)
    st, _ = _strike(r)
    r.strike = st
    from types import SimpleNamespace

    host = SimpleNamespace(unreachable=False)
    r._clamped(st.t_c - 0.1, host)
    assert not getattr(st, "clamped", False)
    host.unreachable = True
    r._clamped(st.t_c - 0.5, host)  # (before its window: not this strike's)
    assert not getattr(st, "clamped", False)
    r._clamped(st.t_c - 0.1, host)
    r._clamped(st.t_c, host)
    assert st.clamped and r.stats["clamped"] == 1  # pyright: ignore[reportAttributeAccessIssue]
    st.kind, st.aimed = "rally", r.planner.T.copy()  # pyright: ignore[reportAttributeAccessIssue]
    nxt = copy.copy(st)
    nxt.t_c, nxt.clamped = st.t_c + st.tf, False  # pyright: ignore[reportAttributeAccessIssue]
    r.past.append(st)
    r.struck = 2
    assert r.bias is not None
    r._learn_aim(nxt)
    assert r.bias.skipped == 1 and r.bias.n == 0
    st.clamped = False  # pyright: ignore[reportAttributeAccessIssue]
    r._learn_aim(nxt)
    assert r.bias.n == 1


def _pending(f, k: int, llr: float = 0.0, y_off: float = 100.0) -> np.ndarray:
    """A filter closing on the face with a bounce on trial that is the estimate itself (equal hypotheses: the frames cannot
    tell them apart, the test's llr stays near 0): `k` frames into it."""
    plane = f.d + f.r
    f.x = np.array([0.0, plane + y_off, 900.0, 0.0, -830.0, 0.0])
    f.P, f.t, f.seen, f.n, f.n_flight = np.diag([9.0] * 3 + [900.0] * 3), 1.0, 1.0, 10, 10
    x = f.x.copy()
    f._cand, f._cand_t = (0.99, x.copy(), f.P.copy(), np.zeros(3), x[3:].copy(), x[:3].copy(), llr, k), f.t
    return x


def test_the_sequential_test_is_truncated_when_neither_bound_is_reached(cam):
    from host.walladapt import SNAP_K
    f = _filter(cam)
    x = _pending(f, SNAP_K - 2)
    z, Rm = x[:3] + [0.0, 2.0, 0.0], np.eye(3) * 64.0
    f._judge(z, Rm)  # one frame short of the limit: carried on, still undecided
    assert f._cand is not None and f.snapped == 0
    assert f._cand[7] == SNAP_K - 1 and abs(f._cand[6]) < 4.0
    f._judge(z, Rm)  # SNAP_K frames and the likelihood ratio between the bounds: dropped, not adopted
    assert f._cand is None and f.snapped == 0 and f.walls == 0


def test_a_hypothesis_pending_when_the_estimate_crosses_the_face_itself_is_moot(cam):
    f = _filter(cam)
    x = _pending(f, 0, y_off=3.0)  # 3 mm off the face at 830 mm/s: the next frame's propagation crosses it
    f._apply_point(f.t + 1 / 120, x[:3] + [0.0, -2.0, 0.0], np.eye(3) * 64.0)
    assert f.walls == 1 and f._cand is None and f.snapped == 0 and not f.faults  # (the wall counted once)


def test_a_failing_test_in_the_snap_is_traced_and_the_frame_goes_on(cam, monkeypatch):
    f = _filter(cam)
    f.x, f.P, f.t, f.n_flight, f.n = np.array([0.0, 0.0, 600.0, 0.0, 0.0, -3000.0]), np.eye(6) * 4.0, 1.0, 20, 20

    def boom(*a):
        raise np.linalg.LinAlgError("singular")
    monkeypatch.setattr(f, "_snap", boom)
    f._cand, f.over = (0.0,) * 8, 1
    Rm = f._prior(f.x[:3] + [1.0, 0.0, 0.0], np.eye(3))
    assert Rm.shape == (3, 3) and f._cand is None and any("snap" in e[1] for e in f.faults) and f.over == 0
    assert f.faults.total == 1


def test_the_nis_count_starts_over_when_the_test_is_not_run_and_a_turn_drops_the_hypothesis(cam):
    f = _filter(cam)
    f.x, f.P, f.t, f.n_flight, f.n = np.array([0.0, 0.0, 600.0, 0.0, 0.0, -3000.0]), np.eye(6) * 4.0, 1.0, 3, 3
    f.over = 1
    f._prior(f.x[:3] + [40.0, 0.0, 0.0], np.eye(3))  # (3 frames after a restart: the test not run)
    assert f.over == 0
    f.over = 1
    f.adapt = False
    f._prior(f.x[:3], np.eye(3))
    assert f.over == 0
    f.adapt = True
    f.n_flight = 20
    f._cand = (0.0,) * 8
    f.set_tilt(np.radians([0.5, 0.0, 0.0]))  # (the state turned: a bounce proposed in the old frame is not kept)
    assert f._cand is None
