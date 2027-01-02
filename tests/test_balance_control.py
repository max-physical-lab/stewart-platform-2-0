"""The balancer (control/balancer.py) and its trials (evals/scenarios.py)."""

import numpy as np
import pytest

from control.balancer import Balancer
from control.ctlkernel import tilt_pose
from control.estimator import ball_accel

from plant.ballbody import pivot
from kin.crank import pose_rotation
from hwc.motor.rate import HOST_HZ
from host.session.simtrial import Trial, fit_lag
from plant.plant import Plant
from evals.scenarios import NAMED, run
from hwc.serve.machine.modes import Follow
from host.session.siminproc import assemble


def test_the_tilt_map_inverts_ball_accel_and_caps_the_tilt():
    pose, c = np.empty(6), np.array([0.0, 0.0, 60.0])
    for a in ([300, -500], [-900, 0], [0, 1200]):
        tilt_pose(a[0], a[1], 0.4, 12.0, c, pose)
        assert ball_accel(pose, 0.4) == pytest.approx(a, abs=1e-9)
        assert pose_rotation(*pose[3:]) @ c + pose[:3] == pytest.approx(c, abs=1e-9)  # turns about the pivot
    tilt_pose(1e5, 1e5, 0.4, 12.0, c, pose)
    assert np.degrees(np.arccos(pose_rotation(*pose[3:])[2, 2])) == pytest.approx(12.0, abs=1e-9)


ACCEL = 2000.0  # deg/s² from rest: the pivot's crank peaks near 2,100 deg/s², the firmware's limit is 5,000 (#1349)


def _tilt_kick(about: np.ndarray) -> float:
    """Ball resting at the center; the plate starts from rest and turns about
    `about` (plate frame) at ACCEL for 60 ms, still turning at the end. Its
    velocity on the plate then, minus the rolling-down part, mm/s."""
    p = Plant("golf")
    sim = assemble(np.random.default_rng(1), plant=p, booted=True)
    host, loop = sim.host, sim.runner
    p.place_ball((0, 0))
    loop.advance(p.t + 0.05)  # (the host holding pose 0: the ball settles)
    assert host.power == "on"  # (a machine not driven holds: the kick would be gravity alone)

    def theta(dt: float) -> float:  # deg
        return 0.5 * ACCEL * dt * dt

    def ramp(dt: float) -> list:
        R = pose_rotation(0, theta(dt), 0)
        return [*(about - R @ about), 0, theta(dt), 0]

    host.mode = Follow(ramp, 0.06)
    t0 = p.t
    while p.t < t0 + 0.06:
        loop.step()
        assert host.power == "on", f"the drives left power at {p.t - t0:.4f} s: the kick is not measured"
    R, _ = p.plate_frame()
    assert np.degrees(np.arccos(np.clip(R[2, 2], -1.0, 1.0))) > 0.5 * theta(0.06)  # the plate turned: it was not held
    ts = np.linspace(0.0, 0.06, 601)
    tilt = np.radians([theta(t) for t in ts])  # the tilt this ramp gives, integrated over the window
    # (the ball is an Optional for the type checker: narrowed here)
    assert p.ball is not None
    gravity = 9810 / (1 + p.ball.k) * np.sum(np.sin(tilt)) * (ts[1] - ts[0])
    return abs(p.ball_state()["vel"][0] - gravity)


def test_turning_about_the_pivot_does_not_throw_the_ball():
    # (1+k)·s̈ = (h + (1+k)·r)·θ̈ + …: about the pose origin (h = 43 mm) the plate's
    # angular acceleration kicks the ball; about the pivot it does not
    p = Plant("golf")
    origin = _tilt_kick(np.zeros(3))
    about_pivot = _tilt_kick(pivot(p))
    assert origin > 50 and about_pivot < 0.2 * origin


def test_the_fitted_lag_is_a_few_milliseconds():
    lag = fit_lag("golf")  # the live machine's (host/emu/cmachine.py wired: the C firmware);
    # the plate sways on its legs (plant/sway.py), so near its resonance it goes a little further than it was asked: a gain above 1
    assert lag["gain"] == pytest.approx(1.0, abs=0.08) and 0.002 < lag["tau"] < 0.008


# s, golf (bench/results/2026-12-12-flick617/: 8 seeds, offset 0.76-0.77, flick 1.36-1.37; six other weight sets give the flick 1.29-1.43,
# none better in every case), so a bound is the measured time plus room, not a target the law is designed to
@pytest.mark.parametrize(("name", "settle_s"), [("offset", 1.0), ("flick", 1.5)])
def test_the_balancer_catches_the_ball(name, settle_s):
    m, log = run(
        NAMED[name], "golf", seed=1, duration=3.5
    )  # the flick comes at 0.5 s; final_rms (the last 0.5 s) is a ball at rest
    assert not m["lost"] and m["settle"] is not None and m["settle"] < settle_s
    cap = Plant("golf").tilt_cap  # about home (as the live machine), the ball's certified cap there
    assert cap is not None
    assert (
        m["final_rms"] < 0.5 and m["hop"] < 1.0 and m["peak_tilt"] <= cap + 0.05
    )  # (the certified cone is the one tilt limit, user 2026-12-14)
    assert np.abs(log["cmd"][:, 2] - Plant("golf").home[2]).max() < 3  # balanced about home, not pose 0


def test_the_filter_follows_the_frames_while_the_machine_is_stopped():
    # stopped (or faulted) the host asks no poses, but frames still come: the filter goes on to them
    p = Plant("golf")
    assert p.ball is not None and p.tilt_cap is not None
    trial = Trial(p, Balancer(p.ball.k, pivot(p), p.tilt_cap))
    start = p.t
    ticks = trial.run(0.2)["crank_t"]
    expected = start + np.arange(round(0.2 * HOST_HZ)) / HOST_HZ
    np.testing.assert_allclose(ticks, expected, rtol=0, atol=p.m.opt.timestep)
    p.place_ball((10, 0))
    trial.run(0.3)
    trial.machine.power("stop")
    trial.run(0.3)
    assert trial.machine.status().state == "stopped" and trial.mode.est.t > p.t - 0.05


def test_the_fitted_lag_follows_the_build_products(monkeypatch):
    import host.session.simtrial as sc

    fits, built = [], ["a"]
    monkeypatch.setattr(sc, "_LAG", {})
    monkeypatch.setattr(sc, "fit_lag", lambda ball: fits.append(built[0]) or {"tau": len(fits)})
    monkeypatch.setattr(sc, "stamp", lambda: tuple(built))
    assert sc.lag("golf") == sc.lag("golf") == 1 and fits == ["a"]  # fitted once a build
    assert sc.lag("pingpong") == 2 and sc.lag("golf") == 1 and fits == ["a", "a"]  # each ball kept
    built[0] = "b"  # npm run build meanwhile: stewart XML is another machine
    assert sc.lag("golf") == 3 and fits == ["a", "a", "b"] and list(sc._LAG) == [("golf", ("b",))]
