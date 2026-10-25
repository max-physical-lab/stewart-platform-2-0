"""The rally host's learners kept honest (docs/rally.md §4.7, the post-merge review of 1ff9604d): the tilt read only off
a still ball's fall (residual χ², horizontal v0, |ρ|, a spin bounded by its prior) and fused across serves so one bad
serve does not stand; the landing's bias gated on its own spread, re-acquired after a step, capped, and not wound up by
a clamped strike; the noise's medians cached and floored; the filter's adaptive prior (weigh, snap, NIS) and its
learners never raising on the tick thread; the plan's estimate not carrying the learners' state."""

import json

import numpy as np
import pytest

from balance.ball import BALLS
from balance.camera import Camera
from catching.flight import drag_c, lift_c
from catching.machine import ASSETS
from catching.offwire import Est
from host import camtilt, tiltlearn
from host.flight import G_MM
from host.wallearn import Aim, Noise
from host.wallflight import WallFlight
from rally.orbit import Setup
from balance.wall import Wall
from returning.nbfly import coeffs, track

BALL = BALLS["tennis"]
C, CL = drag_c(BALL) * 1e-3, lift_c(BALL)
EYE = np.array([0.0, 0.0, 43.0])
PRIOR = np.radians(0.5)


def fall(rho=(0.0, 0.0, 0.0), v0=(0.0, 0.0, 0.0), w=(0.0, 0.0, 0.0), held=0, n=40, seed=2, kick=None):
    """Frames (t, z, R) of a ball let go at 840 mm (still `held` frames first) seen by a camera turned rho: gravity,
    drag and the Magnus lift of spin w (rad/s), a velocity step `kick` (frame, dv mm/s: a hand that met it); noise 1 mm
    across the ray, 20 mm along it."""
    rng = np.random.default_rng(seed)
    t = np.arange(n + held) / 120
    x, v, h, pts = np.array([10.0, -5.0, 840.0]), np.asarray(v0, float), 1e-4, [np.array([10.0, -5.0, 840.0])] * held
    k = 0
    while len(pts) < len(t):
        if abs(k * h - t[len(pts)] + t[held]) < h / 2:
            pts.append(x.copy())
            if kick is not None and len(pts) == kick[0]:
                v = v + np.asarray(kick[1], float)
        a = np.array([0.0, 0.0, -G_MM]) - C * np.linalg.norm(v) * v + CL * np.cross(w, v)
        x, v, k = x + h * v, v + h * a, k + 1
    Rr = camtilt.rot(rho)
    z, R = [], []
    for p in pts:
        q = EYE + Rr @ (p - EYE)
        d = (q - EYE) / np.linalg.norm(q - EYE)
        Cv = np.eye(3) - np.outer(d, d) + 400.0 * np.outer(d, d)
        z.append(q + rng.multivariate_normal(np.zeros(3), Cv))
        R.append(Cv)
    return t, np.array(z), np.array(R)


def read(**kw):
    return camtilt.fit(*fall(**kw), C, PRIOR, CL)


def test_a_still_fall_passes_the_checks_and_reads_the_tilt():
    rho = np.radians([1.2, -0.4, 0.0])
    r = read(rho=rho)
    assert camtilt.check(r) is None and r["dof"] == 2 * 40 - 6
    assert np.all(np.abs(r["rho"][:2] - rho[:2]) < 4 * np.sqrt(np.diag(r["cov"])))
    assert camtilt.significant(r["rho"], r["cov"])


@pytest.mark.parametrize("kw, why", [({"v0": (300.0, 0.0, 0.0)}, "v0"),  # a toss
                                     ({"v0": (0.0, 0.0, 400.0)}, "rise"),  # a toss up
                                     ({"held": 12}, "rise"),  # a held ball let go after 0.1 s (fits a toss up)
                                     ({"held": 36}, "rise"),  # after 0.3 s
                                     ({"kick": (10, (300.0, 0.0, 0.0))}, "chi2"),  # met by a hand mid-fall (a small one reads as a tilt)
                                     ({"rho": np.radians([5.0, 0.0, 0.0])}, "rho")])  # past any mount set up
def test_a_serve_that_is_not_a_still_fall_is_not_read(kw, why):
    assert camtilt.check(read(**kw)) == why


def test_a_spin_within_its_prior_stays_within_the_reads_spread():
    rho = np.radians([0.3, 0.2, 0.0])
    for w in ((camtilt.SPIN, 0.0, 0.0), (0.0, -camtilt.SPIN, 0.0)):
        r = read(rho=rho, w=w)
        assert camtilt.check(r) is None
        assert np.all(np.abs(r["rho"][:2] - rho[:2]) < 4 * np.sqrt(np.diag(r["cov"]))), w
    plain = camtilt.fit(*fall(rho=rho), C, PRIOR, 0.0)  # (no Magnus term: the spin's share not in the covariance)
    assert np.all(np.diag(read(rho=rho)["cov"]) > np.diag(plain["cov"]))


def test_one_bad_serve_does_not_stand_once_others_are_read():
    rho = np.radians([0.8, 0.0, 0.0])
    good = [read(rho=rho, seed=s) for s in (3, 4)]
    bad = read(rho=rho, w=(0.0, 200.0, 0.0), seed=5)  # spun far past the prior: Magnus ∝ τ³ and tilt ∝ τ² are 0.99
    assert camtilt.check(bad) is None  # correlated over a fall, so the checks pass it, its read 1.8° off in ρ_y
    pair = lambda r: (r["rho"][:2], r["cov"])  # noqa: E731
    m_good, _ = _fused([pair(g) for g in good])
    assert abs(pair(bad)[0][1] - m_good[1]) > 5 * np.sqrt(good[0]["cov"][1, 1])
    assert tiltlearn.fuse([pair(good[0]), pair(bad)]) is None  # (two that disagree: neither)
    m, _ = _fused([pair(good[0]), pair(bad), pair(good[1])])
    assert np.allclose(m, m_good)
    one, _ = _fused([pair(bad)])
    assert np.allclose(one, pair(bad)[0], rtol=1e-12) and tiltlearn.fuse([]) is None


def _fused(reads):
    out = tiltlearn.fuse(reads)
    assert out is not None
    return out


def test_the_learner_relearns_at_every_serve_and_degrades_on_a_fault():
    tl = tiltlearn.TiltLearn(C, CL, PRIOR)
    rho = np.radians([0.9, -0.5, 0.0])
    for key, w in enumerate([(0.0, 200.0, 0.0), (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)]):  # a spun serve, two good
        t, z, R = fall(rho=rho, w=w, seed=10 + key)
        d = (z - EYE) / np.linalg.norm(z - EYE, axis=1)[:, None]
        A = np.eye(3) - d[:, :, None] * d[:, None, :]
        for k in range(len(t)):  # (px 1, d_px √400: the fall's own R back from its parts)
            tl.frame(key, t[k], z[k], A[k], R[k] - A[k], 1.0, 1.0)
        if key == 0:
            first = tl.tilt()
    tl.end()
    assert len(tl.reads) == 3 and not np.allclose(first, tl.tilt())
    assert tl.cov is not None and np.all(np.abs(tl.tilt()[:2] - rho[:2]) < 4 * np.sqrt(np.diag(tl.cov)))
    bad = tiltlearn.TiltLearn(C, CL, PRIOR)
    for k in range(16):  # (every R zero: the fit's Cholesky raises on the tick thread)
        bad.frame(0, k / 120, np.array([0.0, 0.0, 800.0 - k]), np.zeros((3, 3)), np.zeros((3, 3)), 1.0, 1.0)
    assert bad.read is None and bad.faults and bad.why["error"] == 1 and not bad.tilt().any()


def test_aim_gate_scales_with_its_spread_and_reacquires_a_step():
    rng = np.random.default_rng(1)
    a = Aim()
    for _ in range(40):
        a.take(rng.normal(0, 20.0, 2))
    gate = np.sqrt(a.gate * (a.var + a.drift ** 2 + a.obs ** 2))
    assert not a.take(a.b + [1.05 * gate, 0.0]) and a.take(a.b + [0.95 * gate, 0.0])
    step = np.array([90.0, -40.0])  # (a mount bumped: 99 mm, past the gate, for good)
    took = [a.take(step + rng.normal(0, 20.0, 2)) for _ in range(12)]
    assert not took[0] and a.reacq == 1 and np.hypot(*(a.b - step)) < 25.0
    wild = Aim()
    assert not any(wild.take(np.array(e)) for e in ([300.0, 0.0], [-300.0, 0.0], [0.0, 300.0]))  # (scattered: kept out)
    assert wild.reacq == 0


def test_aim_is_capped_and_not_wound_up():
    a = Aim(cap=60.0)
    for _ in range(200):  # the landing deaf to the aim (a saturated strike): e = L − aimed grows with b̂
        if not a.take(a.b + np.array([45.0, 0.0])):
            break
    assert float(np.linalg.norm(a.b)) <= 60.0 + 1e-9
    b = a.b.copy()
    assert a.take(b + [40.0, 30.0]) and a.b[0] <= b[0] + 1e-9 and a.b[1] > b[1]  # (at the cap: inward/across only)
    n = a.n
    assert not a.take(b + [10.0, 0.0], clamped=True) and a.n == n and a.skipped == 1


def test_noise_medians_are_cached_and_floored():
    rng = np.random.default_rng(3)
    nz = Noise((0.6, 0.6))
    for k in range(400):
        t = k / 120
        nz.frame(t, (640 + 300 * t + rng.normal(0, 0.9), 480 + rng.normal(0, 0.9)), 80 + rng.normal(0, 1.5), 0)
    fresh = np.sqrt(np.median(nz.s_px) / 0.4549 / 70)
    assert nz.px == pytest.approx(fresh, rel=0.03) and nz._new < 8  # (refreshed within REFRESH frames)
    flat = Noise((0.6, 0.6))
    for k in range(200):  # a frame-correlated error: smooth tracks, 4th differences ~0
        flat.frame(k / 120, (640 + 3 * k, 480.0), 80.0 + 0.01 * k, 0)
    assert flat.px == pytest.approx(0.3 * 0.6) and flat.d_px == pytest.approx(0.3 * 0.6)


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
    f.x, f.P, f.t, f.n_flight = np.array([0.0, 0.0, 600.0, 0.0, 0.0, -3000.0]), np.eye(6) * 4.0, 1.0, 10
    Rm = np.eye(3)
    P0 = f.P.copy()
    f._prior(f.x[:3] + [1.0, 0.0, 0.0], Rm)
    assert f.inflated == 0 and np.array_equal(f.P, P0)
    f._prior(f.x[:3] + [40.0, 0.0, 0.0], Rm)  # NIS 320: P × 10 (the cap)
    assert f.inflated == 1 and np.allclose(f.P, 10 * P0)
    z = f.x[:3] + np.array([0.0, 0.0, -100.0])  # a frame read 100 mm nearer the camera than predicted
    D, Dp = np.linalg.norm(z - cam.eye), np.linalg.norm(f.x[:3] - cam.eye)
    d = (z - cam.eye) / D
    W = f._weigh(z, np.eye(3))
    assert d @ W @ d == pytest.approx((Dp / D) ** 4) and np.trace(W) - d @ W @ d == pytest.approx(2 * (Dp / D) ** 2)
    f.P = np.zeros((6, 6))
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
