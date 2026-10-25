"""The rally host's own pieces (host/rallier.py) without the plant: the reseed on a strike's outcome (and none for a
strike the ball does not meet), the phantom gate, e_w learned off a bounce, the level's SPIN0 and may_trim gating,
the fallback Dribble when the rally's strike does not plan; and the filter (host/wallflight.py) on a noisy state
past the face."""

import json

import numpy as np
import pytest

from balance.ball import BALLS
from balance.camera import Camera
from balance.wall import Wall
from catching.machine import ASSETS
from catching.traj import Path
from host import rallier
from host.rallier import CONNECT, SPIN0, TRIM_LEAD, Rally
from host.returner import WINDOW
from rally import nbwall
from rally.orbit import Setup
from returning.nbfly import coeffs, track
from returning.strike import normal, strike

BALL = BALLS["tennis"]
SETUP = Setup(Wall(distance=0.3, azimuth=270.0), 0.8)


@pytest.fixture(scope="module")
def cam():
    return Camera(json.loads((ASSETS / "rig.json").read_text()))


@pytest.fixture
def rally(cam):
    r = Rally(BALL, cam, SETUP)
    r.paths = r._rest(0.0, 0.0)
    return r


def _strike(r: Rally):
    """A rally strike on the nominal orbit's ball (rally/plan.py; tests/test_rally_core.py's)."""
    o = r.planner.nominal
    x = r.planner.track[int(round((o["t1"] + 0.06) / 1e-3))]
    r.planner.spin = x[6:9]
    rest = tuple(Path(0.0, 0.0).cruise(0.01) for _ in range(3))
    st, info = r.planner.plan(0.015, rest, 0.0, x[:3] * 1e3, x[3:6] * 1e3)
    assert st is not None, info
    return st, x


def _ball_at(r: Rally, t: float, p, v, spin=(0.0, 0.0, 0.0)) -> None:
    f = r.flight
    f.x, f.P, f.t, f.seen, f.n = np.r_[p, v].astype(float), np.diag([4.0] * 3 + [400.0] * 3), t, t, 10
    f.spin = np.asarray(spin, float)


def test_reseed_on_the_strikes_outcome(rally):
    st, x = _strike(rally)
    _ball_at(rally, st.t_c, st.C, st.v_in, x[6:9])
    r0 = rally.flight.resets
    rally._reseed(st, None)
    f = rally.flight
    np.testing.assert_allclose(f.x, np.r_[st.C, st.v_out])
    w = strike(st.v_in * 1e-3, x[6:9], normal(np.radians(st.theta), np.radians(st.phi)), st.u * 1e-3,
               rally.planner.law, BALL)["w"]
    np.testing.assert_allclose(f.spin, w)
    assert f.resets == r0 + 1 and f.spin_known and rally.reseeded is st and rally.confirm == [0, 0]
    assert rally.stats["reseed"] == 1 and rally.contacts[-1][0] == st.t_c


def test_no_reseed_for_a_strike_the_ball_misses(rally):
    st, _ = _strike(rally)
    _ball_at(rally, st.t_c, st.C + [2 * CONNECT, 0.0, 0.0], st.v_in)
    r0 = rally.flight.resets
    rally._reseed(st, None)
    assert rally.flight.resets == r0 and rally.stats["unseeded"] == 1 and rally.reseeded is st
    assert rally.confirm is None


def test_a_phantom_is_forgotten_after_confirm_frames(rally, cam):
    st, x = _strike(rally)
    _ball_at(rally, st.t_c, st.C, st.v_in, x[6:9])
    rally._reseed(st, None)

    class Host:
        def belief(self, t):
            return np.eye(3), None

    flags = []
    for k in range(rallier.CONFIRM):  # the real ball 120 mm off the seeded one (the strike missed it)
        t = st.t_c + 0.01 * (k + 1)
        p = st.C + st.v_out * 0.01 * (k + 1) + [100.0, 60.0, 0.0]
        px = cam.project(p, np.eye(3))
        f = type("F", (), {"t": t, "px": px, "d_px": cam.diameter(p, np.eye(3), BALL.radius * 1e3, px)})()
        flags.append(rally._confirm(f, Host()))
    assert flags == [False] * (rallier.CONFIRM - 1) + [True] and rally.confirm is None
    rally.confirm = [0, 0]  # the seeded ball itself: confirmed
    for k in range(rallier.CONFIRM):
        t = st.t_c + 0.01 * (k + 1)
        p = rally.flight.at(t)["pos"]
        px = cam.project(p, np.eye(3))
        f = type("F", (), {"t": t, "px": px, "d_px": cam.diameter(p, np.eye(3), BALL.radius * 1e3, px)})()
        assert not rally._confirm(f, Host())
    assert rally.confirm is None


@pytest.mark.parametrize("off", [0.0, 8.0, -6.0])
def test_e_w_and_the_face_learned_from_a_bounce(rally, cam, off):
    """The true face `off` mm toward the room from the believed one: the ball turns there, not on the plane crossed."""
    f, e_true = rally.flight, 0.68
    _bounce_at(rally, cam, off, e_true)  # (az 270: the normal +y)
    m0, var0 = rally.ew
    d0, face0 = f.d, rally.planner.W[nbwall.D]
    rally._ew()
    ov = (rally.spec.ew_obs * SETUP.wall.e) ** 2
    e_obs = rally.stats["ew"][-1]
    assert e_obs == pytest.approx(e_true, abs=2e-3)
    assert rally.ew[0] == pytest.approx((m0 / var0 + e_obs / ov) / (1 / var0 + 1 / ov))
    assert rally.planner.W[nbwall.EW] == rally.dribble.W[nbwall.EW] == f.e == rally.ew[0]
    assert rally.stats["wall"][-1] == pytest.approx(off, abs=0.3)  # mm: the face observed
    k = rally.spec.wall_prior ** 2 / (rally.spec.wall_prior ** 2 + rally.spec.wall_obs ** 2)
    assert rally.wd[0] == pytest.approx(k * rally.stats["wall"][-1])  # (fused with the tape's prior)
    assert f.d - d0 == pytest.approx(rally.wd[0]) and (rally.planner.W[nbwall.D] - face0) * 1e3 == pytest.approx(rally.wd[0])
    rally._ew()  # (the same bounce: once)
    assert len(rally.stats["ew"]) == len(rally.stats["wall"]) == 1
    for _ in range(6):  # more bounces off the same wall: each read off the face believed then, the belief converges
        f.walls += 1
        _bounce_at(rally, cam, off - rally.wd[0], e_true)
        rally._ew()
    assert rally.wd[0] == pytest.approx(off, abs=0.4) and rally.stats["wall"][-1] == pytest.approx(off, abs=0.4)


def _bounce_at(rally, cam, off, e, v_pre=(30.0, -2500.0, 400.0), tw=1.0, n=12) -> None:
    """The filter `n` ms after a bounce on a face `off` mm toward the room from the one it believes (crossed at tw)."""
    f, v_pre = rally.flight, np.asarray(v_pre)
    x_cross = np.array([cam.center[0], f.d + f.r, cam.center[2] + 900.0])
    t_b = tw - off / -v_pre[1]
    x_b = x_cross + v_pre * (t_b - tw)
    cd, cl = coeffs(BALL)
    steps = int(round((tw + n * 1e-3 - t_b) / 1e-4))
    x = track(x_b * 1e-3, v_pre * [1.0, -e, 1.0] * 1e-3, np.zeros(3), cd, cl, (tw + n * 1e-3 - t_b) / steps, steps)[-1] * 1e3
    _ball_at(rally, tw + n * 1e-3, x[:3], x[3:])
    f.n, f.wall_at = rally.spec.ew_frames, (tw, v_pre, f.nw * (f.d + f.r))  # (crossed on the face believed)


def test_level_takes_only_balls_not_spinning_with_known_spin(rally):
    st, x = _strike(rally)
    _ball_at(rally, st.t_c, st.C, st.v_in, [0.0, 0.0, 0.2])  # the serve: no strike before, spin known small
    rally._reseed(st, None)
    assert rally.contacts[-1][1] == 0
    rally.past.append(st)
    for spin, known, nth in (([0.0, 0.0, 0.2], True, 0), ([0.0, 3 * SPIN0, 0.0], True, 1), ([0.0, 0.0, 0.2], False, 1)):
        rally.reseeded = None
        _ball_at(rally, st.t_c, st.C, st.v_in, spin)
        rally.flight.spin_known = known  # (False: a ball found again after a lost one)
        rally._reseed(st, None)
        assert rally.contacts[-1][1] == nth, (spin, known)


def test_may_trim_between_strikes(rally):
    st, _ = _strike(rally)
    rally.strike = st
    rally.now = st.t_c - TRIM_LEAD - 0.01
    assert rally.may_trim()  # (no strike before: free until TRIM_LEAD before the contact)
    rally.now = st.t_c - TRIM_LEAD + 0.01
    assert not rally.may_trim()
    rally.past.append(st)
    rally.now = st.t_c + WINDOW / 2
    assert not rally.may_trim()  # (the strike's window)
    rally.now = st.t_c + WINDOW + 0.01
    assert rally.may_trim()


def test_the_fallback_dribbles_when_the_rally_does_not_plan(rally, monkeypatch):
    t, top = 1.0, rally.target
    _ball_at(rally, t, top + [0.0, 0.0, 300.0], [0.0, 50.0, -1500.0])  # coming down onto the plate, off the wall
    monkeypatch.setattr(rally.planner, "plan", lambda *a, **k: (None, {"binding": "reach"}))
    rally._plan(t)
    assert rally.pending is not None and rally.pending[2].kind == "dribble"
    assert rally.stats["fallback"] == 1 and rally.stats["failed"] >= 1


def test_a_noisy_state_past_the_face_bounces(cam):
    from host.wallflight import WallFlight

    f = WallFlight(cam, BALL, lambda t: (-np.inf, 0.0), wall=SETUP.wall, center=cam.center)
    face = cam.center[1] - SETUP.wall.distance * 1e3 + BALL.radius * 1e3  # (az 270: the face at −y)
    x = np.array([cam.center[0], face - 2.0, 900.0, 0.0, -2000.0, 100.0])  # 2 mm behind it, still closing
    out, _, _, _ = f._propagate(x, np.eye(6), 0.0, 0.01, 0, False)
    assert out[4] > 0 and f._crossed is not None and f._crossed[0] == 0.0
    x[1] = face + 30.0  # in front of it: crosses in ~15 ms, found by the crossing's Newton steps
    out, _, _, _ = f._propagate(x, np.eye(6), 0.0, 0.03, 0, False)
    assert out[4] > 0 and abs(f._crossed[0] - 0.015) < 1e-3


def test_paths_are_trimmed_in_place():
    from host.rallier import _trim

    p = Path(0.0, 0.0)
    for k in range(1, 400):
        p.to(0.01 * k, (float(k % 7), 0.0, 0.0))
    held = p  # (a strike holding the same Path object)
    at = p.at(3.5)
    _trim((p,), 3.0)
    assert held.segs is p.segs and len(p.segs) < 120 and p.segs[0].t1 >= 3.0 and p.at(3.5) == at
