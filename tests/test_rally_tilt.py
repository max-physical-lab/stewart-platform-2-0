"""The tilt learner on serves as they come (docs/rally.md §4.9, the post-merge review of ed91425d): a ball held in a hand
and then let go (the fall's onset found in a sliding window), a serve ended by a gap in its frames, the last passing
read kept, the O(n) fusion equal to the leave-one-out it replaces, and the learner end to end through WallFlight."""

import json
from types import SimpleNamespace

import numpy as np
import pytest

from balance.ball import BALLS
from balance.camera import Camera
from catching.machine import ASSETS
from host import camtilt, tiltlearn
from host.flight import FlightSpec
from host.wallflight import WallFlight
from tests.test_rally_robust import C, CL, EYE, PRIOR, fall, fall_exact

RHO = np.radians([1.0, -0.5, 0.0])
BALL = BALLS["tennis"]


def feed(tl, key, t, z, R, t0=0.0):
    """A fall's frames (tests/test_rally_robust.py fall: px 1, d_px 1 with R's parts back out) -> moved per frame."""
    d = (z - EYE) / np.linalg.norm(z - EYE, axis=1)[:, None]
    A = np.eye(3) - d[:, :, None] * d[:, None, :]
    return [tl.frame(key, t0 + t[k], z[k], A[k], R[k] - A[k], 1.0, 1.0) for k in range(len(t))]


@pytest.mark.parametrize("hold", [0.0, 0.3, 1.0, 3.0])
def test_a_ball_held_then_let_go_is_read_from_its_fall(hold):
    """The held frames before the fall (3 s fill the 96-frame window many times over) are not in the fit: the read is
    as good as a ball let go at once (z-score of its error within 4)."""
    held, reads = round(hold * 120), []
    for seed in range(8):
        tl = tiltlearn.TiltLearn(C, CL, PRIOR)
        t, z, R = fall(rho=RHO, held=held, n=40, seed=seed)
        feed(tl, 0, t, z, R)
        assert tl.read is not None, (hold, seed, tl.why)
        rho, cov = tl.read
        assert np.all(np.abs(rho - RHO[:2]) < 4 * np.sqrt(np.diag(cov))), (hold, seed)
        assert tl.k <= tiltlearn.N_MAX and not tl.faults
        reads.append(tl.read)
    fused = tiltlearn.fuse(reads)  # (one read is ~0.22° at 1 px, each shrunk toward 0 by the 0.5° prior: ~0.75° of 1.1°)
    assert fused is not None and np.all(np.abs(fused[0] - RHO[:2]) < np.radians(0.5)) and camtilt.significant(*fused)


def test_a_ball_still_in_the_hand_is_no_read_and_no_fault():
    tl = tiltlearn.TiltLearn(C, CL, PRIOR)
    t, z, R = fall(rho=RHO, held=360, n=0, seed=1)  # (3 s at rest)
    feed(tl, 0, t, z, R)
    assert tl.read is None and tl.onset is None and not tl.faults and not tl.why and tl.k <= tiltlearn.N_MAX


def test_a_toss_after_a_hold_is_still_not_read():
    tl = tiltlearn.TiltLearn(C, CL, PRIOR)
    t, z, R = fall(rho=RHO, held=36, n=40, v0=(300.0, 0.0, 0.0), seed=3)
    feed(tl, 0, t, z, R)
    assert tl.read is None and tl.why.get("v0", 0) > 0


def test_a_serve_ends_at_a_gap_in_its_frames_though_the_key_is_the_same():
    """A ball lost and dropped again: its frames are not the first serve's (the key is the flight's; the gap is the
    frames' own)."""
    tl = tiltlearn.TiltLearn(C, CL, PRIOR)
    t, z, R = fall(rho=RHO, n=40, seed=4)
    feed(tl, 7, t, z, R)
    first = tl.read
    assert first is not None and len(tl.reads) == 0
    t2, z2, R2 = fall(rho=RHO, n=10, seed=5)
    moved = feed(tl, 7, t2, z2, R2, t0=t[-1] + 0.3)
    assert moved[0] and len(tl.reads) == 1 and tl.reads[0] is first  # (the first one's read kept, a new window begun)
    assert tl.nf == 10 and tl.k == 10 and tl.read is None


def test_a_refit_that_fails_leaves_the_last_passing_read_standing():
    tl = tiltlearn.TiltLearn(C, CL, PRIOR)
    t, z, R = fall(rho=RHO, n=60, seed=6, kick=(30, (400.0, 0.0, 0.0)))  # a hand meets it at frame 30
    turned_away = 0
    for k in range(len(t)):
        before, n = tl.read, tl.why.get("chi2", 0)
        moved = feed(tl, 0, t[k:k + 1], z[k:k + 1], R[k:k + 1])[0]
        if tl.why.get("chi2", 0) > n:  # a refit the checks turned away: the last passing read stands, nothing moved
            assert before is not None and tl.read is before and not moved, k
            turned_away += 1
    assert turned_away > 0


def _slow(reads):
    """The fusion as it was (docs/rally.md §4.8): every leave-one-out from scratch."""
    def mean(rs):
        cov = np.linalg.inv(sum(np.linalg.inv(c) for _, c in rs))
        return cov @ sum(np.linalg.solve(c, r) for r, c in rs), cov
    keep = list(reads)
    while keep:
        rho, cov = mean(keep)
        if len(keep) == 1:
            return rho, cov
        d = []
        for i, (r, c) in enumerate(keep):
            m, mc = mean(keep[:i] + keep[i + 1:])
            e = r - m
            d.append(float(e @ np.linalg.solve(c + mc, e)))
        i = int(np.argmax(d))
        if d[i] <= tiltlearn.GATE:
            return rho, cov
        if len(keep) == 2:
            return None
        keep.pop(i)
    return None


SD = np.radians(0.25)


def _read(rng, centre, sd=SD):
    a = rng.normal(size=(2, 2)) * sd
    return centre + rng.normal(0, sd, 2), a @ a.T + np.eye(2) * sd * sd


def test_fuse_drops_two_outliers_among_five_and_equals_the_slow_leave_one_out():
    rng = np.random.default_rng(0)
    c = np.radians([0.8, -0.3])
    good = [_read(rng, c) for _ in range(3)]
    bad = [_read(rng, c + np.radians([4.0, 0.0])), _read(rng, c + np.radians([-1.5, 5.0]))]
    got = tiltlearn.fuse([bad[0], good[0], good[1], bad[1], good[2]])
    ref = _slow([bad[0], good[0], good[1], bad[1], good[2]])
    want = _slow(good)
    assert got is not None and ref is not None and want is not None
    assert np.allclose(got[0], want[0], atol=1e-9) and np.allclose(got[1], want[1], atol=1e-12)
    assert np.allclose(got[0], ref[0], atol=1e-9) and np.allclose(got[1], ref[1], rtol=1e-6)
    for _ in range(200):  # (random sets, with and without outliers: the same answer, or None for both)
        n = int(rng.integers(1, 9))
        rs = [_read(rng, c + (np.radians(rng.normal(0, 3.0, 2)) if rng.random() < 0.3 else 0.0)) for _ in range(n)]
        a, b = tiltlearn.fuse(rs), _slow(rs)
        assert (a is None) == (b is None)
        if a is not None and b is not None:
            assert np.allclose(a[0], b[0], atol=1e-9) and np.allclose(a[1], b[1], rtol=1e-6, atol=1e-14)
    with pytest.raises(ValueError):
        tiltlearn.fuse([(c, np.zeros((2, 2)))])


@pytest.mark.timing  # (wall time: a loaded box stretches it; the ratio of two calls on one box, taken at their best of 7)
def test_the_fusion_is_linear_in_the_reads():
    """Four times the reads cost less than ~6 times the time (the O(n) fusion: a constant per call plus a little per
    read; the leave-one-out it replaced was quadratic, ~16× from 2 to 8 reads)."""
    import time
    rng = np.random.default_rng(1)
    rs = [_read(rng, np.radians([0.5, 0.0])) for _ in range(tiltlearn.READS)]

    def best(n, calls=200):
        times = []
        for _ in range(7):
            t0 = time.perf_counter()
            for _ in range(calls):
                tiltlearn.fuse(rs[:n])
            times.append((time.perf_counter() - t0) / calls)
        return min(times)

    best(8, 20)
    assert best(8) < 6.0 * best(2)


@pytest.fixture(scope="module")
def cam():
    return Camera(json.loads((ASSETS / "rig.json").read_text()))


def _frames(cam, rho, held, n, seed, t0=0.0, px=1.0):
    """Frames (t, pixel, diameter) of a ball let go 600 mm over the plate and seen by a camera turned rho (rad)."""
    start = cam.center + [10.0, -5.0, cam.plate_top + 600.0]
    t, q = fall_exact(rho=rho, held=held, n=n, eye=cam.eye, start=start)
    rng, I3, out = np.random.default_rng(seed), np.eye(3), []
    for tk, qk in zip(t, q):
        u = cam.project(qk, I3)
        d = cam.diameter(qk, I3, BALL.radius * 1e3, u)
        out.append(SimpleNamespace(t=t0 + tk, px=u + rng.normal(0, px, 2), d_px=d + rng.normal(0, px * 5 / 3)))
    return out


def _wf(cam):
    f = WallFlight(cam, BALL, lambda t: (-np.inf, 0.0), FlightSpec(px=1.0, d_px=5 / 3))
    f.tilt_learn = True
    return f


def test_a_held_serve_turns_the_filter_through_wallflight(cam):
    """TiltLearn end to end: the frames of a held then released ball -> `_learn_tilt` -> `set_tilt` -> the filter's
    state turned (`on_turn` called with the rotation), the tilt in use within its own spread of the mount's."""
    for seed in (1, 2, 3):
        f, turns = _wf(cam), []
        f.on_turn = turns.append
        for fr in _frames(cam, RHO, held=90, n=45, seed=seed):
            f.frame(fr, np.eye(3))
        assert turns and f.tilt.any() and f.tilt_cov is not None, (seed, f.tl.why, list(f.faults))
        assert np.all(np.abs(f.tilt[:2] - RHO[:2]) < 4 * np.sqrt(np.diag(f.tilt_cov))), seed
        assert f.faults.total == 0 and f._cand is None


def test_a_ball_lost_and_dropped_again_is_a_second_serve(cam):
    f = _wf(cam)
    first = _frames(cam, RHO, held=0, n=45, seed=4)
    for fr in first:
        f.frame(fr, np.eye(3))
    r0 = f.resets
    assert len(f.tl.reads) == 0 and f.tl.read is not None
    for fr in _frames(cam, RHO, held=0, n=30, seed=5, t0=first[-1].t + 0.5):
        f.frame(fr, np.eye(3))
    assert f.resets == r0 + 1 and len(f.tl.reads) == 1  # (Flight.reset: the flight's key moved on, so did the serve)
    assert f.tl.nf == 30


def test_faults_are_counted_beyond_the_ones_kept():
    fa = tiltlearn.Faults()
    for i in range(40):
        fa.append((float(i), "x"))
    assert len(fa) == 16 and fa.total == 40 and fa[-1][0] == 39.0


def test_a_full_window_with_a_spurious_onset_at_zero_slides_until_the_real_fall_comes():
    """Review of e38727d0: a full window with onset 0 returned without sliding, so a j = 0 the checks never read froze
    it and the real fall never came in. Frozen only when the fall has a read."""
    tl = tiltlearn.TiltLearn(C, CL, PRIOR)
    t, z, R = fall(rho=RHO, held=0, n=tiltlearn.N_MAX + 8, seed=6)
    feed(tl, 0, t[:tiltlearn.N_MAX], z[:tiltlearn.N_MAX], R[:tiltlearn.N_MAX])
    d = (z - EYE) / np.linalg.norm(z - EYE, axis=1)[:, None]
    A = np.eye(3) - d[:, :, None] * d[:, None, :]
    k = tl.k
    assert k == tiltlearn.N_MAX
    tl.onset, tl.read = 0, None  # (a spurious j = 0, no read)
    tl.frame(0, t[k - 1] + 0.008, z[k], A[k], R[k] - A[k], 1.0, 1.0)
    assert tl.k == k - tiltlearn.SLIDE + 1  # (it slid, the frame came in)
    tl.k, tl.onset, tl.read = tiltlearn.N_MAX, 0, (np.zeros(2), np.eye(2))  # (a read: the fall fills the window)
    nf = tl.nf
    tl.frame(0, t[k - 1] + 0.016, z[k + 1], A[k + 1], R[k + 1] - A[k + 1], 1.0, 1.0)
    assert tl.k == tiltlearn.N_MAX and tl.nf == nf  # (frozen: the frame is not needed)


def test_the_faults_copy_keeps_its_count():
    import copy
    fa = tiltlearn.Faults()
    for i in range(40):
        fa.append((float(i), "x"))
    for c in (copy.copy(fa), copy.deepcopy(fa)):
        assert isinstance(c, tiltlearn.Faults) and c.total == 40 and len(c) == 16
