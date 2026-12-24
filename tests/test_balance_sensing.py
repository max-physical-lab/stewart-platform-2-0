"""Camera model, sightline and Kalman filter (hw/camera.py, the sensor module, estimator.py)."""

import numpy as np
import pytest

from hw.camera import Camera, slab_shift
from control.estimator import BallKF, KFSpec
from host.session.simtrial import Trial
from kin.crank import pose_rotation
from plant.plant import Plant
from evals.sensing import check
from hw.camera import CameraSpec
from plant.sensor import Sensor


@pytest.fixture(scope="module")
def cam(rig_json):
    return Camera(rig_json)


def test_field_edges_match_the_twin(cam):
    # twin/camera.py computes the same refracted field with its own scalar formula
    for name, px in (("h", [cam.w, cam.h / 2]), ("v", [cam.w / 2, cam.h]), ("diag", [cam.w, cam.h])):
        p = cam.backproject(np.array(px, float), np.eye(3), cam.center, 0.0)
        assert np.hypot(p[0], p[1]) == pytest.approx(cam.fov["refracted"][name], abs=1e-6)


def test_slab_shift_matches_the_twin(cam):
    th = np.radians(10)
    d = np.array([np.sin(th), 0, np.cos(th)])
    s = slab_shift(d, np.array([0.0, 0, 1]), cam.plate_t, cam.n)
    assert np.linalg.norm(s - (s @ d) * d) == pytest.approx(cam.fov["shift_tilt10_mm"], rel=1e-9)


def test_project_backproject_round_trip_through_a_tilted_plate(cam):
    R, x = pose_rotation(10, -6, 15), cam.center + [5, -8, 12]
    for q in ([60, -40, 21.3], [-110, 70, 20.0], [0, 0, 25.0]):
        q = np.array(q, float)
        px = cam.project(R @ (q + [0, 0, cam.plate_top]) + x, R)
        back = cam.backproject(px, R, x, q[2])
        assert np.abs(back[:2] - q[:2]).max() < 1e-8


def test_mounts_hide_the_ball_only_where_they_are():
    p = Plant("golf")
    s = Sensor(p)
    p.place_ball((0, 0))
    assert s.sight.visible(p.d, p.ball_state()["world"])
    p.place_ball(
        (135 * np.cos(np.radians(204)), 135 * np.sin(np.radians(204)))
    )  # over a mount (210° is the pair's gap)
    assert not s.sight.visible(p.d, p.ball_state()["world"])


def _feed(latency: float, seed: int = 3, until: float = 2.0, spec: KFSpec = KFSpec()) -> BallKF:
    """A ball with a constant 400 mm/s² push the model does not know; frames
    on the ticks where 120 Hz meets 800 Hz (every 1/40 s), late by `latency`,
    exposed until 50 ms before `until` so that every one has arrived."""
    rng, kf = np.random.default_rng(seed), BallKF(0.4, spec)
    dt, frame, pending = 1 / 800, 1 / 120, []
    truth = lambda t: np.array([20 + 30 * t + 200 * t * t, -10 - 15 * t])
    noise = {}
    for i in range(round(until / dt) + 1):
        t = i * dt
        kf.predict(t, np.zeros(2))
        if t < until - 0.05 and abs(t / frame - round(t / frame)) < 1e-9:
            noise[round(t / frame)] = rng.normal(0, 0.3, 2)
            pending.append((t, truth(t) + noise[round(t / frame)]))
        while pending and pending[0][0] + latency <= t + 1e-12:
            kf.correct(*pending.pop(0))
    return kf


def test_late_frames_give_the_same_estimate_as_timely_ones():
    a, b = _feed(0.0), _feed(0.02)  # rewind + replay is exact
    assert a.x is not None and b.x is not None
    assert np.allclose(a.x, b.x, atol=1e-9) and np.allclose(a.P, b.P, atol=1e-9)


def test_the_filter_learns_an_unmodeled_push():
    # slowly, and the slower the more white acceleration the filter allows (the
    # default 1000 lets flicks pass as velocity; the balancer integrates the rest):
    # at 300, ~90 % by 6 s
    s = _feed(0.02, until=6.0, spec=KFSpec(accel=300)).state()
    assert s["bias"] == pytest.approx([400, 0], abs=60)  # mm/s²
    assert s["vel"] == pytest.approx([30 + 400 * 6.0, -15], abs=30)  # ~12 mm/s rms over seeds


def test_open_loop_sensing_is_sharp_and_beats_the_latest_frame():
    r = check("golf", duration=1.2)
    assert r["seen"] == 1.0
    assert max(r["frame_rms"]) < 0.2 and max(r["est_rms"]) < 0.3 and max(r["vel_rms"]) < 10
    assert min(r["latest_rms"]) > 2.5 * max(r["est_rms"])  # the latency is compensated (~4×)


def test_a_parked_ball_is_not_seen():
    p = Plant("golf")
    s, frames = Sensor(p), []
    while p.t < 0.05:
        p.step()
        frames += s.update()
    assert frames and all(f.px is None for f in frames + list(s.queue))


def test_frames_must_come_after_the_filter_and_within_its_history():
    kf = BallKF(0.4)
    kf.predict(0.01, np.zeros(2))
    with pytest.raises(ValueError):
        kf.correct(0.02, np.zeros(2))
    with pytest.raises(ValueError):
        kf.predict(0.005, np.zeros(2))
    for latency in (0.0, 0.2):
        with pytest.raises(ValueError):
            Trial(Plant("golf"), lambda t, e: np.zeros(6), camera=CameraSpec(latency=latency))


def test_the_host_reads_frames_with_its_belief_of_the_plate():
    # wobbling plate: the setpoint leads the platform by the servo lag (~4 ms); read LAG late it is where the platform
    # was, so frames land well under the filter's 0.5 mm
    assert max(check("golf", duration=1.0)["frame_rms"]) < 0.12


def test_diameter_given_its_pixel_is_the_diameter_projected_anew(cam):
    # the sensor hands over the pixel it just projected (plant/sensor.py): no second projection, same bits
    for R, x in ((np.eye(3), cam.center), (pose_rotation(10, -6, 15), cam.center + [5, -8, 12])):
        for q in ([60, -40, 21.3], [-110, 70, 20.0], [0, 0, 25.0], [0, 0, 80.0]):
            c = R @ (np.array(q, float) + [0, 0, cam.plate_top]) + x
            px = cam.project(c, R)
            assert cam.diameter(c, R, 21.3, px) == cam.diameter(c, R, 21.3)


def test_a_parked_ball_is_not_projected(monkeypatch):
    # plant/sensor.py: not placed -> a frame without a pixel, and no projection (its fixed-point iteration) made for it
    p = Plant("golf")
    s = Sensor(p)
    monkeypatch.setattr(s.cam, "project", lambda *a, **k: pytest.fail("projected a parked ball"))
    f = s._expose(p.t)
    assert f.px is None and f.d_px is None and np.array_equal(f.truth, p.ball_state()["pos"][:2])


def test_the_kalman_matrices_are_the_ones_numpy_builds():
    # BallKF.fq fills its own buffers entry by entry: the bits of building F, g, Q anew with numpy
    kf, s = BallKF(0.4), KFSpec()
    for dt in (1 / 800, 1 / 800 + 3e-17, 1.25e-3 * 7, 0.15, 1e-9, 0.2437):
        F, g, Q = (a.copy() for a in kf.fq(dt))
        F0 = np.array([[1, dt, dt * dt / 2], [0, 1, dt], [0, 0, 1]])
        g0 = np.array([dt * dt / 2, dt, 0])
        Q0 = s.accel**2 * np.outer(g0, g0) / dt + np.diag([0, 0, s.bias_walk**2 * dt])
        assert F.tobytes() == F0.tobytes() and g.tobytes() == g0.tobytes() and Q.tobytes() == Q0.tobytes(), dt


def test_the_blur_of_a_frame_is_noise_beyond_every_frames():
    one, other = BallKF(0.4, KFSpec(meas_mm=3.0, adapt=0.0)), BallKF(0.4, KFSpec(meas_mm=5.0, adapt=0.0))
    for n in range(1, 40):
        for kf, blur in ((one, 16.0), (other, 0.0)):
            kf.predict(n * 0.01, np.array([200.0, -50.0]))
            kf.correct(n * 0.01 - 0.004, np.array([np.sin(n), 0.1 * n]), blur)
        assert one.x is not None and other.x is not None
        assert np.allclose(one.x, other.x, rtol=1e-12) and np.allclose(one.P, other.P, rtol=1e-12)


def test_a_frame_older_than_the_history_is_dropped_and_any_other_is_used():
    # BallKF.correct finds the last tick at or before the exposure (bisect over the time-ordered history)
    kf = BallKF(0.4)
    kf.correct(0.0, np.array([5.0, -3.0]))  # the first frame
    for k in range(1, 400):
        kf.predict(k * 1.25e-3, np.array([0.0, 0.0]))
    times = [h[0] for h in kf.hist]
    assert times[0] > 1e-3
    assert kf.x is not None
    x = kf.x.copy()
    kf.correct(times[0] - 1e-3, np.array([9.0, 9.0]))
    assert np.array_equal(kf.x, x) and kf.seen == 0.0  # too late to use
    for t_meas in (times[0], times[5], times[5] + 1e-4, times[-1] - 1e-9, times[-1], kf.t):
        kf.correct(t_meas, np.array([9.0, 9.0]))
        assert kf.seen == t_meas


def test_camera_fps_has_one_owner(rig_json):
    """rig JSON's camera.fps (twin/camera.py SPEC) is what the sensor's exposure period runs at: a changed SPEC fails here."""
    fps = rig_json["camera"]["fps"]
    assert CameraSpec().fps == fps


def _still(kf, rng, sigma, n, t0=0.0, dt=0.01, at=(0.0, 0.0)):
    """n frames of a ball at rest read with noise sigma (mm), each after the filter has predicted to it."""
    for i in range(n):
        t = t0 + dt * i
        kf.predict(t, np.zeros(2))
        kf.correct(t, np.array(at) + rng.normal(size=2) * sigma)
    return t0 + dt * n


def test_the_adaptive_noise_is_the_default_at_scale_two():
    from control.estimator import KFSpec

    assert KFSpec().adapt == 0.02 and KFSpec().adapt_scale == 2.0


def test_the_gain_follows_the_frames_scatter_and_never_uses_less_than_meas_mm():
    rng = np.random.default_rng(0)
    var = {}
    for sigma in (0.2, 3.0):
        kf = BallKF(0.4)
        _still(kf, rng, sigma, 1500)
        var[sigma] = kf.noise_var()
    assert var[0.2] == kf.spec.meas_mm**2  # quieter than meas_mm: its own
    assert 0.5 * 4 * 3.0**2 < var[3.0] < 2 * 4 * 3.0**2  # adapt_scale² · σ²


def test_the_first_frames_use_meas_mm_not_a_multiple_of_it():
    kf = BallKF(0.4)
    assert kf.noise_var() == kf.spec.meas_mm**2
    _still(kf, np.random.default_rng(1), 0.3, 6)  # nothing adapts before the fourth frame, little after
    assert kf.noise_var() == kf.spec.meas_mm**2


@pytest.mark.parametrize("outlier_mm", [10.0, 20.0, 100.0])
def test_one_misdetected_frame_does_not_blind_the_filter(outlier_mm):
    rng = np.random.default_rng(2)
    kf = BallKF(0.4)
    t = _still(kf, rng, 0.8, 400)  # a noisy camera, long settled
    base = kf.noise_var()
    kf.predict(t, np.zeros(2))
    kf.correct(t, np.array([outlier_mm, 0.0]))  # the camera found something else
    peak = kf.noise_var()
    _still(kf, rng, 0.8, 10, t0=t + 0.01)  # 0.1 s of ordinary frames
    assert peak < 1.5 * base and kf.noise_var() <= 1.5 * base, (outlier_mm, base, peak, kf.noise_var())


def test_a_gap_in_the_frames_does_not_read_as_noise():
    rng = np.random.default_rng(3)
    kf = BallKF(0.4)
    t = _still(kf, rng, 0.8, 400)
    before = kf.r
    _still(
        kf, rng, 0.8, 1, t0=t + 0.12, at=(60.0, 0.0)
    )  # 0.12 s without a frame (occluded; past it the host forgets the ball), the ball elsewhere
    assert kf.recent_frames == 1  # the parabola over the gap was not drawn
    _still(kf, rng, 0.8, 8, t0=t + 0.13, at=(60.0, 0.0))
    assert kf.r < 1.5 * before


@pytest.mark.parametrize("bad", [(np.nan, 0.0), (0.0, np.inf), (np.nan, np.nan)])
def test_a_frame_without_a_finite_position_is_no_sighting(bad):
    kf = BallKF(0.4)
    for i in range(10):
        kf.predict(i * 0.005, np.zeros(2))
        kf.correct(i * 0.005, np.array([1.0, 2.0]))
    seen, before = kf.seen, kf.state()["pos"].copy()
    kf.predict(0.05, np.zeros(2))
    kf.correct(0.05, np.array(bad))
    assert kf.seen == seen and np.isfinite(kf.state()["pos"]).all()
    kf.predict(0.055, np.zeros(2))
    kf.correct(0.055, np.array([1.0, 2.0]))
    assert np.allclose(kf.state()["pos"], before, atol=0.5) and np.isfinite(kf.state()["vel"]).all()
