"""The ball detector on frames drawn from the camera model (vision/synth.py): accuracy against `Camera.project` /
`Camera.diameter`, the sphere's-center-from-the-outline recovery, the printed markers, the glare, no ball."""

import os
from pathlib import Path

import cv2
import numpy as np
import pytest

from core.rig import rig_of
from host.rules.applied import Applied
from hw.ball import BALLS
from hw.camera import Camera
from kin.crank import pose_rotation
from vision import ellipse, markers, synth
from vision.cli import ball_gate
from vision.detect import HOUGH_D, STILL_PX, Detector, DetectorSpec
from vision.validate import Case, camera, scene
from tests.allowance import allowed


@pytest.fixture(scope="module")
def cam(rig_json):
    return camera()


def rim_ellipse(cam, R, c, r):
    """The outline of the sphere exactly: the tangent cone's rim, through the lens, fitted (no image, no noise)."""
    px = cam.project(c, R)
    d = cam.ray_of(px)
    dist = np.linalg.norm(c - cam.eye - cam._shift(d, R))
    al = np.arcsin(r / dist)
    e1 = np.cross(d, [0, 0, 1.0])
    e1 /= np.linalg.norm(e1)
    e2 = np.cross(d, e1)
    rim = [
        np.cos(al) * d + np.sin(al) * (np.cos(t) * e1 + np.sin(t) * e2)
        for t in np.linspace(0, 2 * np.pi, 64, endpoint=False)
    ]
    return px, ellipse.fit(np.array([cam.pixel_of(v) for v in rim]))


@pytest.mark.parametrize("xy,h", [((0, 0), 20), ((100, 0), 20), ((-90, 70), 20), ((60, 20), 1200), ((80, -60), 300)])
def test_the_spheres_center_and_minor_axis_come_from_the_outline_exactly(cam, xy, h):
    R, x = synth.level_plate(cam)
    c = x + np.array([xy[0], xy[1], cam.plate_top + h])
    px, e = rim_ellipse(cam, R, c, 20.0)
    assert e is not None
    got = ellipse.center_of(e, cam.f, cam.cx, cam.cy)
    assert np.hypot(*(np.array(got) - px)) < 0.01  # px
    assert abs(2 * e[3] - cam.diameter(c, R, 20.0, px)) < 0.01
    if xy == (100, 0):  # the ellipse's own center is 5.6 px off: what the cone inversion is for
        assert np.hypot(*(np.array(e[:2]) - px)) > 4


CASES = [
    Case((20.0, -10.0), 25.0),
    Case((-40.0, 30.0), 300.0),
    Case((60.0, 20.0), 1200.0),
    Case((100.0, 0.0), 20.0),
    Case((-90.0, 70.0), 40.0),
    Case((-60.0, -60.0), 150.0),
    Case((70.0, 60.0), 600.0, (0, 0, 7, 6.0, -5.0, 10.0)),
]


def detect_all(cam, im, spec=DetectorSpec(), decoys=False, cases=CASES, track=False, radius=20.0):
    det = Detector(spec, cam.f, (cam.cx, cam.cy))
    rng = np.random.default_rng(3)
    out = []
    for c in cases:
        R, x, ball = scene(cam, c)
        px, d = synth.truth(cam, R, ball, radius)
        img = synth.render(cam, R, x, ball, radius, im, rng)
        prior = (px[0] + 2, px[1] - 2, d * 1.03) if track else None
        r = det.detect(img, prior, markers.decoys(cam, R, x) if decoys else None)
        out.append((r, px, d))
    return out


def test_pixel_and_diameter_errors_are_a_fraction_of_the_filters_assumed_noise(cam):
    res = detect_all(cam, synth.Imaging())
    assert all(r is not None for r, _, _ in res)
    err = np.array([r.px - px for r, px, _ in res])
    derr = np.array([r.d_px - d for r, _, d in res])
    assert (
        np.abs(err).max() < 0.4
    )  # px: the filters assume 0.6 rms (FlightSpec.px of the removed flight module, 3417ee79)
    assert np.sqrt((err**2).mean()) < 0.2
    assert (
        -2.0 < derr.min() and derr.max() < 0.5
    )  # the edge-fit bias: ≈ −1 px (docs/hardware/camera.md), no scatter beyond 0.4
    assert all(r.conf > 0.7 for r, _, _ in res)


def test_tracking_from_a_prior_agrees_with_acquiring(cam):
    a = detect_all(cam, synth.Imaging(), cases=CASES[:4])
    t = detect_all(cam, synth.Imaging(), cases=CASES[:4], track=True)
    for (ra, _, _), (rt, _, _) in zip(a, t, strict=True):
        assert rt is not None and rt.mode == "track" and ra.mode == "acquire"
        assert np.hypot(*(ra.px - rt.px)) < 0.3 and abs(ra.d_px - rt.d_px) < 0.5


def test_a_ball_cut_by_printed_markers_is_still_found(cam):
    on = [Case((float(a), float(b)), 20.0) for a, b in ((-80, 40), (0, 0), (40, -40), (80, 0))]  # centered on a marker
    res = detect_all(cam, synth.Imaging(), cases=on)
    assert all(
        r is not None and np.hypot(*(r.px - px)) < 0.8 for r, px, _ in res
    )  # ≤ 0.6 px measured (an ink dot over the limb)


def test_a_dark_ball_needs_the_markers_as_decoys(cam):
    im, spec = synth.Imaging(polarity="dark"), DetectorSpec(polarity="dark")
    cs = CASES[:3]
    blind = detect_all(cam, im, spec, cases=cs)
    assert any(
        r is None or np.hypot(*(r.px - px)) > 5 for r, px, _ in blind
    )  # a printed dot is as round and as dark as it
    told = detect_all(cam, im, spec, decoys=True, cases=cs)
    assert all(r is not None and np.hypot(*(r.px - px)) < 0.5 for r, px, _ in told)


@pytest.mark.parametrize("polarity", ["dark", "bright"])
@pytest.mark.parametrize(
    "xy,radius,cover",
    [
        ((0.0, 0.0), 33.5, None),
        ((45.0, -30.0), 33.5, None),
        ((82.0, 22.0), 17.5, "left"),
        ((-70.0, 45.0), 33.5, "curved"),
    ],
)
def test_a_ball_as_big_as_a_tennis_ball_is_acquired_whatever_its_shade(cam, polarity, xy, radius, cover):
    """A block across half the diameter leaves the projected center in place but less certain (#2049)."""
    gate = ball_gate(cam, radius)
    assert gate["d_min"] >= HOUGH_D  # this ball takes the circle seeds
    det = Detector(DetectorSpec(**gate), cam.f, (cam.cx, cam.cy))
    R, x, ball = scene(cam, Case(xy, radius))
    px, d = synth.truth(cam, R, ball, radius)
    im = synth.Imaging(polarity=polarity, markers=cover is not None, glare=cover is not None)
    img = synth.render(cam, R, x, ball, radius, im, np.random.default_rng(3))
    full = det.detect(img)
    assert full is not None and np.hypot(*(full.px - px)) < 1.0 and abs(full.d_px - d) < 0.02 * d
    if cover is None:
        return
    _, rim = rim_ellipse(cam, R, ball, radius)
    assert rim is not None
    u, v = rim[:2]  # the outline's center differs from the projected ball center near the rail
    if cover == "left":
        img[:, : round(u)] = 8
    else:
        cv2.circle(img, (round(u), round(v + d)), round(d), 8, -1)
    for mode, prior in (("acquire", None), ("track", (px[0] + 2, px[1] - 2, 1.03 * d))):
        r = det.detect(img, prior)
        assert r is not None and r.mode == mode
        assert np.hypot(*(r.px - px)) < 0.6 and abs(r.d_px - d) < 0.02 * d
        assert det.spec.min_conf <= r.conf < full.conf


@pytest.mark.parametrize("radius", [20.0, 21.34, 33.5, 37.0])
def test_a_detector_expecting_a_tennis_ball_finds_any_balls_size(cam, radius):
    """Ping-pong, golf, tennis, baseball: the size is read, not assumed (the host tells them apart, control/ballgate.py)."""
    cs = [Case((0.0, 0.0), radius), Case((45.0, -30.0), radius)]
    res = detect_all(
        cam, synth.Imaging(markers=False, glare=False), DetectorSpec(**ball_gate(cam, 33.5)), cases=cs, radius=radius
    )
    assert all(r is not None and np.hypot(*(r.px - px)) < 1.0 and abs(r.d_px - d) < 0.03 * d for r, px, d in res)


# The tennis ball as REAL's camera shows it, each number measured on 60 full-size pictures (2026-12-25): its limb a step of about 100 gray levels,
# noise of 1.6 whatever the level, sharpened. (Imaging's own noise is five times that, and hides the halo.)
CAMERA_NOISE = 1.6
REAL_TENNIS = synth.Imaging(
    markers=False, glare=False, ball_albedo=0.6, ambient=0.95, read_noise=CAMERA_NOISE, shot_gain=0.0, sharpen=1.05
)


def test_the_halo_of_the_cameras_sharpening_is_no_part_of_the_outline(cam):
    """#2019: a second edge lies 3 px outside the ball's; the outline, or a part of it, was read from it in some frames, and the ball hopped 0.5 mm.
    Read from where a moving ball's track looks for it, a pixel off."""
    places = [(54.4, 16.0), (55.0, 54.0), (-60.0, 40.0), (20.0, -70.0), (-30.0, -30.0), (70.0, 20.0), (0.0, 60.0)]
    det, rng = Detector(DetectorSpec(**ball_gate(cam, 33.5)), cam.f, (cam.cx, cam.cy)), np.random.default_rng(0)
    off, wide = [], []
    for xy in places:
        R, x, ball = scene(cam, Case(xy, 33.5))
        px, d = synth.truth(cam, R, ball, 33.5)
        for _ in range(4):
            r = det.detect(synth.render(cam, R, x, ball, 33.5, REAL_TENNIS, rng), (px[0] + 0.7, px[1] - 0.7, d))
            assert r is not None and r.mode == "track"
            off.append(np.hypot(*(r.px - px)))
            wide.append(abs(r.d_px - d))
    assert max(off) < 0.1 and max(wide) < 0.5, (np.round(off, 2), np.round(wide, 1))  # px (0.2 mm is 0.6 px)


@pytest.mark.parametrize("radius", [33.5, 20.0, 21.34])  # tennis, ping-pong, golf
@pytest.mark.parametrize("smear_px", [12.0, 20.0])
def test_a_smeared_ball_is_read_in_the_middle_of_its_smear(cam, radius, smear_px):
    """#2063: at 12-20 px of smear the outline fit took either side of the smear (about 1 mm ahead or behind, by
    the picture's noise); told how far the ball moves over the exposure, it reads the middle, and stands the
    smear being 20 % and 10 deg wrong."""
    expo = 0.004  # the REAL ball profile's exposure
    im = synth.Imaging(
        markers=False,
        glare=False,
        ball_albedo=0.6,
        ambient=0.95,
        read_noise=CAMERA_NOISE,
        shot_gain=0.0,
        sharpen=1.05,
        exposure=expo,
    )
    det = Detector(DetectorSpec(**ball_gate(cam, radius)), cam.f, (cam.cx, cam.cy))
    dirw = cam.right * np.cos(0.6) + cam.up * np.sin(0.6)
    turn = np.radians(10.0)
    wrong = 1.2 * np.array([[np.cos(turn), -np.sin(turn)], [np.sin(turn), np.cos(turn)]])
    for xy in ((30.0, -20.0), (-60.0, 40.0)):
        R, x, ball = scene(cam, Case(xy, radius))
        px, d = synth.truth(cam, R, ball, radius)
        v = dirw * (smear_px / expo / (d / (2 * radius)))
        sv = cam.project(ball + v * expo / 2, R) - cam.project(ball - v * expo / 2, R)
        u = sv / np.hypot(*sv)
        for seed in range(4):
            img = synth.render(cam, R, x, ball, radius, im, np.random.default_rng(seed), velocity=v)
            for given in (sv, wrong @ sv):
                r = det.detect(img, (px[0] + 0.7, px[1] - 0.7, d, float(given[0]), float(given[1])))
                assert r is not None and r.mode == "track"
                e = r.px - px
                assert abs(e @ u) < 0.75 and abs(e @ np.array([-u[1], u[0]])) < 0.5, (radius, smear_px, xy, seed, e)
                assert abs(r.d_px - d) < 0.04 * d


@pytest.mark.parametrize(
    "limb, near, radii, arc",
    [
        pytest.param(40.0, 100.0, (4.0, 400.0), 180, id="a thing 2.5 times as strong outside it"),
        pytest.param(110.0, -110.0, (-8.0, -4.0), 180, id="a print as strong inside it"),
        pytest.param(110.0, 20.0, (-3.5, 0.0), 360, id="the halo's brighter side inside it"),
        pytest.param(110.0, 110.0, (0.0, 48.0), 180, id="white-ring"),
        pytest.param(110.0, 110.0, None, 180, id="sticker-margin"),
    ],
)
def test_an_edge_close_to_the_balls_own_is_not_read_for_it(cam, limb, near, radii, arc):
    """Over `arc` degrees of its outline the ball has an edge of the other sign beside its own: a white bar of the plate behind a faint ball, a dark
    ring printed on it, or a sixth as strong what the sharpening leaves inside. The ball's own edge is read."""
    at, radius = np.array([700.0, 450.0]), 105.0
    v, u = np.mgrid[0 : cam.h, 0 : cam.w].astype(np.float32)
    out, turn = np.hypot(u - at[0], v - at[1]) - radius, np.degrees(np.arctan2(v - at[1], u - at[0])) % 360
    if radii is None:
        strip = (out >= 0) & (np.abs(u - at[0]) < 1.15 * radius) & (v < at[1] + 1.4 * radius)
    else:
        strip = (out >= radii[0] if near == limb else out > radii[0]) & (out < radii[1])
    img = 100.0 + np.where(out < 0, limb, 0.0) + np.where(strip & (turn < arc), near, 0.0)
    if near == limb:
        img += 42 * np.maximum(0, 1 - (1 + out / radius) ** 2) + 0.06 * (u - at[0])
    img = cv2.GaussianBlur(img.astype(np.float32), (0, 0), 0.7)
    det = Detector(DetectorSpec(d_min=60.0, d_max=330.0, d_expect=2 * radius, polarity="either"))
    for seed in range(8):
        noise = np.random.default_rng(seed).normal(0, CAMERA_NOISE, u.shape)
        frame = np.clip(np.rint(img + noise), 0, 255).astype(np.uint8)
        if near == limb:
            found = det.detect(frame)
            assert found is not None and np.hypot(*(found.px - (at + 0.5))) < 0.6
        r = det.detect(frame, prior=(at[0] + 1.0, at[1], 2 * radius))
        assert r is not None and np.hypot(*(r.px - (at + 0.5))) < 0.2 and abs(r.d_px - 2 * radius) < 0.4, (seed, r)


@pytest.mark.parametrize(
    "decoy", ["glare and markers", "empty", "sticker", "reflection", "oval", "ring", "holes", "spots", "open half"]
)
def test_no_ball_is_no_detection_even_with_glare_and_markers(cam, decoy):
    R, x = synth.level_plate(cam)
    rng = np.random.default_rng(1)
    far = np.array([5000.0, 5000.0, 5000.0])  # off the image: only background, glare, markers
    dots = decoy == "glare and markers"
    im = synth.Imaging(markers=dots, glare=dots or decoy == "reflection")
    img = synth.render(cam, R, x, far, 20.0, im, rng)
    if decoy == "sticker":
        dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_250)
        img[432:528, 592:688] = 160
        img[444:516, 604:676] = cv2.aruco.generateImageMarker(dictionary, 171, 72)
    elif decoy == "reflection":
        cv2.line(img, (420, 410), (860, 550), 245, 11)
    elif decoy == "oval":
        cv2.ellipse(img, (640, 480), (95, 75), 45, 0, 360, 200, -1)
    elif decoy == "ring":
        cv2.circle(img, (640, 480), 79, 210, 7)
    elif decoy == "open half":
        # The missing half is in the open. Even a track must see evidence of a cover.
        cv2.ellipse(img, (640, 480), (79, 79), 0, -90, 90, 160, -1)
    elif decoy in ("holes", "spots"):
        cv2.rectangle(img, (525, 365), (755, 595), 8, -1)
        for at in [(580, 420), (700, 420), (640, 540)]:
            cv2.circle(img, at, 21, 105 if decoy == "holes" else 245, -1)
    spec = DetectorSpec() if dots else DetectorSpec(**ball_gate(cam, 20.0))
    det = Detector(spec, cam.f, (cam.cx, cam.cy))
    assert det.detect(img) is None
    assert det.detect(img, (640.0, 480.0, 158.0)) is None


def test_noise_and_blur_degrade_gracefully(cam):
    cs = CASES[1:3]
    ok = detect_all(cam, synth.Imaging(read_noise=6.0, blur_px=1.0), cases=cs)
    assert all(r is not None and np.hypot(*(r.px - px)) < 0.6 for r, px, _ in ok)
    gone = detect_all(cam, synth.Imaging(read_noise=40.0), cases=cs)
    assert all(r is None or r.conf < 0.9 for r, _, _ in gone)  # never a confident wrong answer
    assert all(r is None or np.hypot(*(r.px - px)) < 3 for r, px, _ in gone)


def test_the_pixel_convention_is_the_models(cam):
    """pixel i covers [i, i+1): a ball at the optical center is detected at (w/2, h/2), not (w/2 − 0.5, h/2 − 0.5)."""
    R = pose_rotation(0, 0, 0)
    x = cam.center
    c = x + R @ np.array([0.0, 0.0, cam.plate_top + 60.0])
    img = synth.render(cam, R, x, c, 20.0, synth.Imaging(markers=False, glare=False), np.random.default_rng(0))
    r = Detector(DetectorSpec(), cam.f, (cam.cx, cam.cy)).detect(img)
    assert r is not None and np.hypot(*(r.px - [cam.cx, cam.cy])) < 0.15


def test_a_spot_of_the_room_is_left_out_and_only_that_spot(cam):
    """#630: vision/sensor.py's spots: a candidate within STILL_PX of one is dropped, the same ball a little away is not."""
    R, x = pose_rotation(0, 0, 0), cam.center
    img = synth.render(
        cam,
        R,
        x,
        x + R @ np.array([0.0, 0.0, cam.plate_top + 60.0]),
        20.0,
        synth.Imaging(markers=False, glare=False),
        np.random.default_rng(0),
    )
    det = Detector(DetectorSpec(), cam.f, (cam.cx, cam.cy))
    found = det.detect(img)
    assert found is not None
    u, v = found.px
    assert det.detect(img, spots=[(u, v)]) is None
    assert det.detect(img, (u, v, found.d_px), spots=[(u, v)]) is None  # (the track on it too)
    assert det.detect(img, spots=[(u + 3 * STILL_PX, v)]) is not None


def test_a_ball_hardly_brighter_than_the_ceiling_is_tracked_through_a_lamps_reflection(cam):
    """A white dimpled ball on a lit ceiling (REAL 2026-12-14, #1016): the outline is 6 gray levels, under the fixed floor of an edge, while the
    dimples and the lamp's reflection across it are not. With no outline of strong edges, the edges over the noise are what is looked at."""
    d, at = 200.0, np.array([700.0, 450.0])
    v, u = np.mgrid[0 : cam.h, 0 : cam.w].astype(np.float32)
    inside = np.hypot(u - at[0], v - at[1]) < d / 2
    det = Detector(DetectorSpec(d_min=60.0, d_max=330.0, d_expect=d, polarity="either"))
    for seed in range(8):
        rng = np.random.default_rng(seed)
        bumps = cv2.GaussianBlur(rng.normal(0, 1, u.shape).astype(np.float32), (0, 0), 3.0)
        img = 175.0 + 8.0 * (u / cam.w - 0.5) + np.where(inside, 6.0 + 3.0 * bumps / bumps.std(), 0.0)
        img = cv2.GaussianBlur(img.astype(np.float32), (0, 0), 1.5)
        cv2.line(img, (560, 560), (690, 400), 255.0, 9)
        frame = np.clip(np.rint(img + rng.normal(0, 1.0, img.shape)), 0, 255).astype(np.uint8)
        r = det.detect(frame, prior=(at[0] + 0.5, at[1] + 0.5, d))
        assert r is not None and r.conf >= det.spec.min_conf and np.hypot(*(r.px - (at + 0.5))) < 3.0, seed


def test_a_search_compares_every_size_by_confidence_not_expected_size_first(cam):
    """A marginal expected-size circle (conf 0.66 over a 240° arc) beside a clear ball of another
    size (REAL 2026-12-17, #1040; the gate expects 200 px, the ball is 130): the search used to take
    the expected size at min_conf unseen and never look at the ball."""
    thing, ball = np.array([380.0, 330.0]), np.array([900.0, 620.0])
    v, u = np.mgrid[0 : cam.h, 0 : cam.w].astype(np.float32)
    round_at = np.degrees(np.arctan2(v - thing[1], u - thing[0])) % 360
    img = (
        100.0
        + np.where((np.hypot(u - thing[0], v - thing[1]) < 105) & (round_at < 240), 40.0, 0.0)
        + np.where(np.hypot(u - ball[0], v - ball[1]) < 65, 70.0, 0.0)
    )
    det = Detector(DetectorSpec(d_min=60.0, d_max=330.0, d_expect=200.0, polarity="either"))
    for seed in range(8):
        noise = np.random.default_rng(seed).normal(0, 1.0, u.shape)
        frame = np.clip(np.rint(cv2.GaussianBlur(img.astype(np.float32), (0, 0), 1.5) + noise), 0, 255).astype(np.uint8)
        r = det.detect(frame)
        assert r is not None and np.hypot(*(r.px - (ball + 0.5))) < 3.0, seed


def test_a_search_drops_the_candidates_its_inside_rejects(cam):
    """`inside` (#1170): a search keeps only the candidates it accepts, however confident the
    rejected one is; rejecting every candidate is no detection."""
    left, right = np.array([380.0, 330.0]), np.array([900.0, 620.0])
    v, u = np.mgrid[0 : cam.h, 0 : cam.w].astype(np.float32)
    img = (
        100.0
        + np.where(np.hypot(u - left[0], v - left[1]) < 100, 60.0, 0.0)
        + np.where(np.hypot(u - right[0], v - right[1]) < 65, 70.0, 0.0)
    )
    det = Detector(DetectorSpec(d_min=60.0, d_max=330.0, d_expect=200.0, polarity="either"))
    for seed in range(4):
        noise = np.random.default_rng(seed).normal(0, 1.0, u.shape)
        frame = np.clip(np.rint(cv2.GaussianBlur(img.astype(np.float32), (0, 0), 1.5) + noise), 0, 255).astype(np.uint8)
        got = det.detect(frame, inside=lambda d: d.px[0] < 600)
        assert got is not None and np.hypot(*(got.px - (left + 0.5))) < 3.0, seed
        assert det.detect(frame, inside=lambda d: False) is None, seed


def test_a_search_takes_no_outline_of_faint_edges_before_a_ball(cam):
    """A round thing of the expected size whose outline is strong over only part of the way (the rest 3 gray levels) beside a clear ball of
    another size: the faint edges of a track, used in a search, took the thing and never looked at the ball (REAL 2026-12-14, #1032).
    With no ball there yet, nothing is found; once it is, it is the first thing found."""
    thing, ball = np.array([380.0, 330.0]), np.array([900.0, 620.0])
    v, u = np.mgrid[0 : cam.h, 0 : cam.w].astype(np.float32)
    round_at = np.degrees(np.arctan2(v - thing[1], u - thing[0])) % 360
    empty = 100.0 + np.where(np.hypot(u - thing[0], v - thing[1]) < 100, np.where(round_at < 200, 60.0, 3.0), 0.0)
    full = empty + np.where(np.hypot(u - ball[0], v - ball[1]) < 65, 70.0, 0.0)
    det = Detector(DetectorSpec(d_min=60.0, d_max=330.0, d_expect=200.0, polarity="either"))
    for seed in range(8):
        noise = np.random.default_rng(seed).normal(0, 1.0, u.shape)
        before, after = (
            np.clip(np.rint(cv2.GaussianBlur(x.astype(np.float32), (0, 0), 1.5) + noise), 0, 255).astype(np.uint8)
            for x in (empty, full)
        )
        assert det.detect(before) is None, seed
        r = det.detect(after)
        assert r is not None and np.hypot(*(r.px - (ball + 0.5))) < 3.0, seed


REAL_FRAMES = Path(os.environ.get("SP2_DETECT_FRAMES", "~/sp2-state/fixtures/detect")).expanduser()


@pytest.mark.skipif(not (REAL_FRAMES / "calibration.json").exists(), reason="no saved REAL frames on this machine")
@allowed(premise="the REAL frames are kept outside the repo, where they show the room: this node has none")
def test_a_search_of_saved_trial_starts_reports_only_the_ball(rig_json):
    """Trial-start frames of REAL runs, kept outside the repo (they show the room), each searched with no prior: what is found is the ball.
    PNGs named <run>_<frame>_<u>_<v> (half size; u, v the ball's full-size px) beside the calibration of the camera that took them (#1032)."""
    cam = Applied.load(REAL_FRAMES / "calibration.json").camera(Camera(rig_of()))
    det = Detector(DetectorSpec(**ball_gate(cam, BALLS["tennis"].radius * 1000)), cam.f, (cam.cx, cam.cy))
    wrong = []
    for path in sorted(REAL_FRAMES.glob("*.png")):
        half = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
        assert half is not None, path
        img = cv2.resize(half, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
        at = np.array(path.stem.split("_")[-2:], float)
        if (r := det.detect(img)) is not None and np.hypot(*(r.px - at)) > 60.0:
            wrong.append((path.name, r.px.round().tolist(), round(float(r.d_px))))
    assert not wrong


EVAL_CLIPS = Path(os.environ.get("SP2_DETECT_EVAL", "~/sp2-state/fixtures/detect-eval")).expanduser()


@pytest.mark.skipif(not list(EVAL_CLIPS.glob("board-still-*.npz")), reason="no board-still eval clips on this machine")
@allowed(premise="the detecteval clips are kept outside the repo, where they show the room: this node has none")
def test_a_search_of_the_marker_board_alone_finds_no_ball():
    """The printed marker board with no ball on it (detecteval clips, kept outside the repo): the search
    answers nothing (ACQUIRE_CONF, #1095: at min_conf 0.5 the board's own circles passed at 0.51-0.53)."""
    from bench.detecteval import full, load, scene
    from hw.ball import BENCH

    view = scene(EVAL_CLIPS / "calibration.json")
    det = Detector(
        DetectorSpec(**ball_gate(view.cam, BALLS[BENCH].radius * 1000)), view.cam.f, (view.cam.cx, view.cam.cy)
    )
    for path in sorted(EVAL_CLIPS.glob("board-still-*.npz")):
        clip = load(path)
        for i in range(0, len(clip.jpeg), 4):
            frame = full(clip.jpeg[i])
            gray = cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY) if frame.ndim == 3 else frame
            assert det.detect(gray) is None, (path.name, i)
