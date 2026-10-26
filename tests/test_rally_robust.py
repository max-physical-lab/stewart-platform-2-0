"""The rally host's learners kept honest (docs/rally.md §4.7, the post-merge review of 1ff9604d): the tilt read only off
a still ball's fall (residual χ², horizontal v0, |ρ|, a spin bounded by its prior) and fused across serves so one bad
serve does not stand; the landing's bias gated on its own spread, re-acquired after a step, capped, and not wound up by
a clamped strike; the noise's medians cached and floored; the tilt learner never raising on the tick thread (the
filter's adaptive prior: test_rally_adapt.py)."""


import numpy as np
import pytest

from balance.ball import BALLS
from catching.flight import drag_c, lift_c
from host import camtilt, tiltlearn
from host.flight import G_MM
from host.wallearn import Aim, Noise

BALL = BALLS["tennis"]
C, CL = drag_c(BALL) * 1e-3, lift_c(BALL)
EYE = np.array([0.0, 0.0, 43.0])
PRIOR = np.radians(0.5)


def fall_exact(rho=(0.0, 0.0, 0.0), v0=(0.0, 0.0, 0.0), w=(0.0, 0.0, 0.0), held=0, n=40, kick=None, eye=EYE,
               start=(10.0, -5.0, 840.0)):
    """(t, q): a ball let go at `start` (still `held` frames first) as a camera at `eye` turned rho sees it, no noise:
    gravity, drag and the Magnus lift of spin w (rad/s), a velocity step `kick` (frame, dv mm/s: a hand that met it)."""
    t = np.arange(n + held) / 120
    x, v, h, pts = np.array(start, float), np.asarray(v0, float), 1e-4, [np.array(start, float)] * held
    k = 0
    while len(pts) < len(t):
        if abs(k * h - t[len(pts)] + t[held]) < h / 2:
            pts.append(x.copy())
            if kick is not None and len(pts) == kick[0]:
                v = v + np.asarray(kick[1], float)
        a = np.array([0.0, 0.0, -G_MM]) - C * np.linalg.norm(v) * v + CL * np.cross(w, v)
        x, v, k = x + h * v, v + h * a, k + 1
    Rr, eye = camtilt.rot(rho), np.asarray(eye, float)
    return t, np.array([eye + Rr @ (p - eye) for p in pts])


def fall(seed=2, eye=EYE, **kw):
    """Frames (t, z, R) of `fall_exact`'s ball: noise 1 mm across the ray, 20 mm along it."""
    t, q = fall_exact(eye=eye, **kw)
    rng, eye = np.random.default_rng(seed), np.asarray(eye, float)
    z, R = [], []
    for p in q:
        d = (p - eye) / np.linalg.norm(p - eye)
        Cv = np.eye(3) - np.outer(d, d) + 400.0 * np.outer(d, d)
        z.append(p + rng.multivariate_normal(np.zeros(3), Cv))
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
