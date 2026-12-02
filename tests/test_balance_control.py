"""The balancer (control/balancer.py) and its trials (evals/scenarios.py)."""

import numpy as np
import pytest

from control.balancer import Balancer, ControlSpec, gains, tilt_for

from plant.ballbody import pivot
from control.estimator import ball_accel
from kin.crank import pose_rotation
from host.session.simtrial import Trial, fit_lag
from plant.plant import Plant
from evals.scenarios import NAMED, run
from host.session.host import Follow, Host
from host.emu.cmachine import CMachine
from host.session.runner import Runner


def test_the_lqr_closes_a_stable_loop():
    K = gains(ControlSpec())
    A = np.diag([1.0, 1.0, 1.0], 1)
    B = np.array([0, 0, 0, 1.0])
    assert np.real(np.linalg.eigvals(A - np.outer(B, K))).max() < 0


def test_tilt_for_inverts_ball_accel_and_caps_the_tilt():
    k = 0.4
    for a in ([300, -500], [-900, 0], [0, 1200]):
        roll, pitch = tilt_for(np.array(a, float), k, 12.0)
        assert ball_accel([0, 0, 0, roll, pitch, 0], k) == pytest.approx(a, abs=1e-9)
    roll, pitch = tilt_for(np.array([1e5, 1e5]), k, 12.0)
    normal = pose_rotation(roll, pitch, 0)[:, 2]
    assert np.degrees(np.arccos(normal[2])) == pytest.approx(12.0, abs=1e-9)


def test_balancer_turns_the_plate_about_its_pivot():
    p = Plant("golf")
    assert p.ball is not None
    c = pivot(p)
    assert c[2] == pytest.approx(p.plate_top + (1 + p.ball.k) * p.ball.radius_mm)
    bal = Balancer(p.ball.k, c)
    bal.a = np.array([600.0, -400.0])
    pose = bal(0.0, {"ok": False})
    R = pose_rotation(*pose[3:])
    assert R @ c + pose[:3] == pytest.approx(c, abs=1e-9)  # the pivot stays put


def _tilt_kick(about: np.ndarray) -> float:
    """Ball resting at the center; the plate pitches 0 -> 6° in 60 ms about
    `about` (plate frame). Its velocity on the plate at the end, minus the
    rolling-down part, mm/s."""
    p = Plant("golf")
    m = CMachine(plant=p).boot()
    host = Host(p.rig)
    m.calibrate_host(host)
    loop = Runner(host, m)
    p.place_ball((0, 0))
    loop.advance(p.t + 0.05)  # (the host holding pose 0: the ball settles)

    def ramp(dt: float) -> list:
        R = pose_rotation(0, 6.0 * dt / 0.06, 0)
        return [*(about - R @ about), 0, 6.0 * dt / 0.06, 0]

    host.mode = Follow(ramp, 0.06)
    t0 = p.t
    while p.t < t0 + 0.06:
        loop.step()
    v = p.ball_state()["vel"][0]
    assert p.ball is not None
    gravity = 9810 * np.sin(np.radians(3)) / (1 + p.ball.k) * 0.06  # mean tilt 3° over 60 ms
    return abs(v - gravity)


def test_turning_about_the_pivot_does_not_throw_the_ball():
    # (1+k)·s̈ = (h + (1+k)·r)·θ̈ + …: about the pose origin (h = 43 mm) the ramp's
    # start and stop kick the ball; about the pivot they cancel
    p = Plant("golf")
    origin = _tilt_kick(np.zeros(3))
    about_pivot = _tilt_kick(pivot(p))
    assert origin > 50 and about_pivot < 0.2 * origin


def test_the_fitted_lag_is_a_few_milliseconds():
    lag = fit_lag("golf")  # the live machine's (host/emu/cmachine.py wired: the C firmware)
    assert lag["gain"] == pytest.approx(1.0, abs=0.02) and 0.002 < lag["tau"] < 0.008


@pytest.mark.parametrize("name", ["offset", "flick"])
def test_the_balancer_catches_the_ball(name):
    m, log = run(NAMED[name], "golf", seed=1, duration=2.5)  # the flick comes at 0.5 s
    assert not m["lost"] and m["settle"] is not None and m["settle"] < 1.2
    cap = Plant("golf").tilt_cap  # about home (as the live machine), the ball's certified cap there
    assert cap is not None
    assert m["final_rms"] < 0.5 and m["hop"] < 1.0 and m["peak_tilt"] <= min(12.0, cap) + 0.05
    assert np.abs(log["cmd"][:, 2] - Plant("golf").home[2]).max() < 3  # balanced about home, not pose 0


def test_the_filter_follows_the_frames_while_the_machine_is_stopped():
    # stopped (or faulted) the host asks no poses, but frames still come: the filter goes on to them
    p = Plant("golf")
    assert p.ball is not None
    trial = Trial(p, Balancer(p.ball.k, pivot(p)))
    trial.run(0.2)
    p.place_ball((10, 0))
    trial.run(0.3)
    trial.machine.power("stop")
    trial.run(0.3)
    assert trial.machine.status().state == "stopped" and trial.mode.est.t > p.t - 0.05


def test_the_fitted_lag_follows_the_build_products(monkeypatch):
    import host.session.simtrial as sc

    fits, built = [], ["a"]
    monkeypatch.setattr(sc, "_LAG", {})
    monkeypatch.setattr(sc, "fit_lag", lambda ball, servo=None, j0=None: fits.append(built[0]) or {"tau": len(fits)})
    monkeypatch.setattr(sc, "stamp", lambda: tuple(built))
    assert sc.lag("golf") == sc.lag("golf") == 1 and fits == ["a"]  # fitted once a build
    assert sc.lag("pingpong") == 2 and sc.lag("golf") == 1 and fits == ["a", "a"]  # each ball kept
    built[0] = "b"  # npm run build meanwhile: stewart XML is another machine
    assert sc.lag("golf") == 3 and fits == ["a", "a", "b"] and list(sc._LAG) == [("golf", ("b",), "null", None)]
    assert sc.lag("golf", j0=2e-5) == 4 and sc.lag("golf") == 3  # another drive (a sysid refit) is another fit
