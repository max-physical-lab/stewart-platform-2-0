"""Camera model, sightline and Kalman filter (balance/camera.py, sensor.py, estimator.py)."""

import numpy as np
import pytest

from balance.camera import Camera, slab_shift
from balance.estimator import BallKF, KFSpec
from balance.loop import Trial
from balance.kin import pose_rotation
from balance.plant import Plant
from balance.sensing import check
from balance.sensor import CameraSpec, Sensor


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
    p.place_ball((135 * np.cos(np.radians(204)), 135 * np.sin(np.radians(204))))  # over a mount (210° is the pair's gap)
    assert not s.sight.visible(p.d, p.ball_state()["world"])


def _feed(latency: float, seed: int = 3, until: float = 2.0, spec: KFSpec = KFSpec()) -> BallKF:
    """A ball with a constant 400 mm/s² push the model does not know; frames
    on the ticks where 120 Hz meets 800 Hz (every 1/40 s), late by `latency`,
    exposed until 50 ms before `until` so that every one has arrived."""
    rng, kf = np.random.default_rng(seed), BallKF(0.4, spec)
    dt, frame, pending = 1 / 800, 1 / 120, []
    truth = lambda t: np.array([20 + 30 * t + 200 * t * t, -10 - 15 * t])  # noqa: E731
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
    assert np.allclose(a.x, b.x, atol=1e-9) and np.allclose(a.P, b.P, atol=1e-9)


def test_the_filter_learns_an_unmodeled_push():
    # slowly, and the slower the more white acceleration the filter allows (the
    # default 1000 lets flicks pass as velocity; the balancer integrates the rest):
    # at 300, ~90 % by 6 s
    s = _feed(0.02, until=6.0, spec=KFSpec(accel=300)).state()
    assert s["bias"] == pytest.approx([400, 0], abs=60)  # mm/s²
    assert s["vel"] == pytest.approx([30 + 400 * 6.0, -15], abs=30)  # ~12 mm/s rms over seeds


def test_open_loop_sensing_is_sharp_and_beats_the_latest_frame():
    r = check("golf", "command", duration=1.2)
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
    # wobbling plate: the setpoint leads the platform by the servo lag (~4 ms);
    # the encoders, polled at 100 Hz and carried forward at the host's own
    # rate estimate, are about as good (measured 0.0757 vs 0.0790 mm); both
    # well under the filter's 0.5 mm
    a, b = check("golf", "command", duration=1.0), check("golf", "encoders", duration=1.0)
    assert max(a["frame_rms"]) < 0.12 and max(b["frame_rms"]) < 0.12


def test_a_weight_and_where_it_stood_hide_nothing_else():
    p = Plant("golf")
    s = Sensor(p)
    p.place_ball((60, 0))
    p.ext.weight(p.m, 0.5, (0.0, 0.0))  # at the center: not between the camera and the ball at 60 mm
    p._forward()
    assert s.sight.visible(p.d, p.ball_state()["world"])
    p.ext.weight(p.m, 0.0)  # lifted: its geometry stays where it stood, out of the rays (group 3)
    p.place_ball((0, 0))
    p._forward()
    assert s.sight.visible(p.d, p.ball_state()["world"])


def test_diameter_given_its_pixel_is_the_diameter_projected_anew(cam):
    # the sensor hands over the pixel it just projected (balance/sensor.py): no second projection, same bits
    for R, x in ((np.eye(3), cam.center), (pose_rotation(10, -6, 15), cam.center + [5, -8, 12])):
        for q in ([60, -40, 21.3], [-110, 70, 20.0], [0, 0, 25.0], [0, 0, 80.0]):
            c = R @ (np.array(q, float) + [0, 0, cam.plate_top]) + x
            px = cam.project(c, R)
            assert cam.diameter(c, R, 21.3, px) == cam.diameter(c, R, 21.3)


def test_camera_fps_has_one_owner(rig_json):
    """rig.json's camera.fps (twin/camera.py SPEC) is what the sensor's exposure period and the catch's onboard
    camera run at: a changed SPEC fails here instead of leaving both at 120 (audit A58)."""
    from catching.observe import Onboard

    fps = rig_json["camera"]["fps"]
    assert CameraSpec().fps == fps
    assert Onboard.from_rig(rig_json).fps == fps
