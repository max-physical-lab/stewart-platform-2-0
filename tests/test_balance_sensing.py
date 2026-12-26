"""Camera model, sightline and Kalman filter (hw/camera.py, the sensor module, estimator.py), and how well the host knows the ball open loop (`check`).

`check`: the plate wobbles under a ball let go off center; the host streams those poses and runs the sensor and estimator
(host/session/simtrial.py), reading frames with its belief of the plate pose (host/session/host.py pose_at). Against the truth:
frame: each frame's position against where the ball was at its exposure; estimate: the filter's position and velocity for now;
latest: the newest frame taken as now (no latency compensation)."""

import mujoco
import numpy as np
import pytest

from hw.camera import Camera, slab_shift
from control.estimator import BallKF, KFSpec
from host.session.simtrial import Trial
from kin.crank import pose_rotation
from plant.plant import Plant
from hw.camera import CameraSpec, ball_stream
from plant.sensor import Sensor


SETTLE = 0.4  # s before errors count (the filter's first frames)


def wobble(amp_deg: float = 1.5):
    def policy(t: float, _est: dict) -> np.ndarray:
        return np.array([0, 0, 0, amp_deg * np.sin(2 * np.pi * 1.0 * t), amp_deg * np.sin(2 * np.pi * 0.8 * t + 1), 0])

    return policy


def check(ball: str = "golf", duration: float = 1.5, seed: int = 1, camera: CameraSpec | None = None) -> dict:
    p = Plant(ball)
    camera = ball_stream() if camera is None else camera
    trial = Trial(p, wobble(), camera=camera, seed=seed)
    t0 = p.t  # the run's start: the machine's boot has taken plant time
    p.place_ball((20, -10))
    log = trial.run(duration)
    keep = log["t"] > t0 + SETTLE
    frames = [f for f in log["frames"] if f.t > t0 + SETTLE]
    seen = [f for f in frames if f.xy is not None]
    meas = np.array([f.xy - f.truth for f in seen])
    est = (log["est_pos"] - log["pos"])[keep]
    vel = (log["est_vel"] - log["vel"])[keep]
    # the newest frame at each logged instant, taken as the present
    ready = np.array([f.ready for f in seen])
    latest = []
    for t, truth in zip(log["t"][keep], log["pos"][keep], strict=True):
        i = np.searchsorted(ready, t, side="right") - 1
        if i >= 0:
            latest.append(seen[i].xy - truth)
    rms = lambda a: np.sqrt(np.mean(np.asarray(a) ** 2, axis=0)).tolist()
    return {
        "seen": len(seen) / max(1, len(frames)),
        "frame_rms": rms(meas),
        "est_rms": rms(est),
        "vel_rms": rms(vel),
        "latest_rms": rms(latest),
    }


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


def _feed(latency: float, seed: int = 3, until: float = 2.0, push: float = 400.0) -> BallKF:
    """A ball with a constant `push` (mm/s²) the model does not know; frames
    on the ticks where 120 Hz meets 800 Hz (every 1/40 s), late by `latency`,
    exposed until 50 ms before `until` so that every one has arrived."""
    rng, kf = np.random.default_rng(seed), BallKF(0.4, radius_mm=20.0)
    dt, frame, pending = 1 / 800, 1 / 120, []
    truth = lambda t: np.array([20 + 30 * t + push / 2 * t * t, -10 - 15 * t])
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
    assert np.allclose(a.x, b.x, atol=1e-6)


def test_the_filter_learns_an_unmodeled_push():
    """As much as a plate 1.4° off its level gives."""
    s = _feed(0.02, until=4.0, push=150.0).state()
    assert s["bias"] == pytest.approx([150, 0], abs=60)  # mm/s²
    assert s["vel"] == pytest.approx([30 + 150 * 4.0, -15], abs=30)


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


def test_a_ball_unlike_all_round_is_seen_off_its_middle_by_the_side_it_shows():
    """0.4 mm an axis, another after 5 mm of way, and the same again on the same side; the ball itself lies still."""
    p = Plant("tennis:sight=4e-4,sight_len=5e-3,relief_seed=3")
    p.place_ball((20, -10))
    s = Sensor(p, CameraSpec(noise_px=0.0))
    qa = p.reads._ball_ids()[0]

    def off(turn: np.ndarray) -> np.ndarray:
        p.d.qpos[qa + 3 : qa + 7] = turn / np.linalg.norm(turn)
        mujoco.mj_forward(p.m, p.d)
        f = s._expose(p.t)
        assert f.px is not None and p.ball is not None and np.allclose(f.truth, (20, -10), atol=0.01)
        R, x = p.plate_frame()
        return s.cam.backproject(f.px, R, 1e3 * x, p.ball.radius_mm)[:2] - f.truth

    turns = np.random.default_rng(0).normal(size=(300, 4))
    errors = np.array([off(q) for q in turns])
    assert np.sqrt((errors**2).mean(0)) == pytest.approx([0.4, 0.4], rel=0.25)
    assert off(turns[0]) == pytest.approx(errors[0], abs=1e-9)
    one = turns[0] / np.linalg.norm(turns[0])
    small = off(one + 0.005 * np.array([-one[1], one[0], one[3], -one[2]]))  # 0.01 rad: 0.3 mm of way
    assert np.abs(small - errors[0]).max() < 0.1


def test_frames_must_come_after_the_filter_and_within_its_history():
    kf = BallKF(0.4, radius_mm=20.0)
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


def test_the_blur_of_a_frame_is_noise_beyond_every_frames():
    one = BallKF(0.4, KFSpec(meas_mm=3.0, adapt=0.0), radius_mm=20.0)
    other = BallKF(0.4, KFSpec(meas_mm=5.0, adapt=0.0), radius_mm=20.0)
    for n in range(1, 40):
        for kf, blur in ((one, 16.0), (other, 0.0)):
            kf.predict(n * 0.01, np.array([200.0, -50.0]))
            kf.correct(n * 0.01 - 0.004, np.array([np.sin(n), 0.1 * n]), blur)
        assert one.x is not None and other.x is not None
        assert np.allclose(one.x, other.x, rtol=1e-12) and np.allclose(one.P, other.P, rtol=1e-12)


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


def _var(kf) -> float:
    """The frames' variance the gain is told (mm²)."""
    kf.state()
    return max(kf.spec.meas_mm**2, kf.spec.adapt_scale**2 * kf.noise)


def test_the_gain_follows_the_frames_scatter_and_never_uses_less_than_meas_mm():
    rng = np.random.default_rng(0)
    var, scale = {}, KFSpec().adapt_scale
    for sigma in (0.1, 3.0):
        kf = BallKF(0.4, radius_mm=20.0)
        _still(kf, rng, sigma, 1500)
        var[sigma] = _var(kf)
    assert var[0.1] == KFSpec().meas_mm ** 2  # quieter than meas_mm: its own
    assert 0.5 * scale**2 * 3.0**2 < var[3.0] < 2 * scale**2 * 3.0**2


def test_the_first_frames_use_meas_mm_not_a_multiple_of_it():
    kf = BallKF(0.4, radius_mm=20.0)
    assert _var(kf) == pytest.approx(kf.spec.meas_mm**2)
    _still(kf, np.random.default_rng(1), 0.3, 6)  # nothing adapts before the fourth frame, little after
    assert _var(kf) == pytest.approx(kf.spec.meas_mm**2, rel=0.2)


@pytest.mark.parametrize("outlier_mm", [10.0, 20.0, 100.0])
def test_one_misdetected_frame_does_not_blind_the_filter(outlier_mm):
    rng = np.random.default_rng(2)
    kf = BallKF(0.4, radius_mm=20.0)
    t = _still(kf, rng, 0.8, 400)  # a noisy camera, long settled
    base = _var(kf)
    kf.predict(t, np.zeros(2))
    kf.correct(t, np.array([outlier_mm, 0.0]))  # the camera found something else
    peak = _var(kf)
    _still(kf, rng, 0.8, 10, t0=t + 0.01)  # 0.1 s of ordinary frames
    assert peak < 1.5 * base and _var(kf) <= 1.5 * base, (outlier_mm, base, peak, _var(kf))


def test_a_gap_in_the_frames_does_not_read_as_noise():
    rng = np.random.default_rng(3)
    kf = BallKF(0.4, radius_mm=20.0)
    t = _still(kf, rng, 0.8, 400)
    before = _var(kf)
    # 0.12 s without a frame (occluded; past it the host forgets the ball), the ball elsewhere
    _still(kf, rng, 0.8, 9, t0=t + 0.12, at=(60.0, 0.0))
    assert _var(kf) < 1.5 * before


@pytest.mark.parametrize("bad", [(np.nan, 0.0), (0.0, np.inf), (np.nan, np.nan)])
def test_a_frame_without_a_finite_position_is_no_sighting(bad):
    kf = BallKF(0.4, radius_mm=20.0)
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
