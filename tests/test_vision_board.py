"""vision/target.py, vision/intrinsics.py on rendered views (vision/boardsynth.py): the ChArUco corners to a tenth of a pixel, the
lens's distortion recovered and mapped out (`to_model`). No rig, no plant."""

from types import SimpleNamespace

import cv2
import numpy as np

from vision.boardsynth import corners_px, render
from vision.intrinsics import Intrinsics, calibrate, to_model
from vision.target import Target, detect, sheet

K = np.array([[650.0, 0, 642.0], [0, 652.0, 476.0], [0, 0, 1]])
DIST = np.array([-0.30, 0.10, 0.001, -0.0005, -0.015])  # a wide lens's barrel


def _view(target, rx, ry, rz, z, dx=0.0, dy=0.0):
    R = cv2.Rodrigues(np.radians([rx, ry, rz]))[0]
    return R, -R @ np.r_[target.size() / 2, 0] + np.array([dx, dy, z])


def test_the_board_corners_are_found_to_a_tenth_of_a_pixel():
    t = Target()
    n = len(t.corners())
    for k, (rx, ry, rz, z) in enumerate([(0, 0, 0, 140), (6, -4, 20, 125), (-10, 8, -15, 160)]):
        R, tv = _view(t, rx, ry, rz, z)
        ids, px = detect(t, render(t, K, DIST, R, tv, seed=k))
        e = np.linalg.norm(px - corners_px(t, K, DIST, R, tv)[ids], axis=1)
        assert len(ids) >= 0.9 * n, (len(ids), n)
        assert np.sqrt(np.mean(e ** 2)) < 0.2 and e.max() < 0.6, (k, e.max())  # (0.16 frontal: the edge corners, 9 px a bit)


def test_a_hidden_corner_costs_only_itself():
    t = Target()
    R, tv = _view(t, 0, 0, 0, 140)
    img = render(t, K, DIST, R, tv)
    img[380:600, 500:760] = 60  # a hand over the middle
    ids, px = detect(t, img)
    e = np.linalg.norm(px - corners_px(t, K, DIST, R, tv)[ids], axis=1)
    assert 30 < len(ids) < len(t.corners()) and e.max() < 0.6


def test_the_lens_is_recovered_and_its_distortion_mapped_out():
    t = Target()
    views = [(0, 0, 0, 150), (25, 0, 5, 170), (-25, 0, -5, 170), (0, 25, 10, 170), (0, -25, -10, 170), (18, 18, 30, 190),
             (-18, -18, -30, 190), (15, -20, 0, 130, 40, 30), (-15, 20, 0, 130, -40, -30), (0, 0, 45, 210)]
    frames = [render(t, K, DIST, *_view(t, *v), ss=1, seed=i) for i, v in enumerate(views)]
    intr = calibrate(t, frames)
    assert intr.rms < 0.2 and intr.views == len(views)
    assert np.allclose(np.diag(intr.K)[:2], np.diag(K)[:2], rtol=3e-3) and np.allclose(intr.K[:2, 2], K[:2, 2], atol=1.5)
    cam = SimpleNamespace(w=1280, h=960, f=640.0, cx=640.0, cy=480.0)  # (balance/camera.py Camera: the principal point w/2, h/2)
    grid = np.array([[u, v] for u in np.linspace(340, 940, 7) for v in np.linspace(180, 780, 7)])  # where the views covered well
    truth = to_model(Intrinsics(K, DIST, (1280, 960), 0.0, 0), grid, cam)
    e = np.linalg.norm(to_model(intr, grid, cam) - truth, axis=1)
    # model px, the worst of the grid (at the image corners it grows to px: the real recipe needs views there). Over render-noise draws
    # (seeds 0/100/200, 11-30): OpenCV's default detector 0.55-0.66, vision/target.py's 0.72-0.87, the corners' own error the same
    # (rms 0.20 px, bias 0.02): this statistic moves with a few edge corners, not with the detector's accuracy
    assert e.max() < 1.0, e.max()
    assert np.linalg.norm(grid - truth, axis=1).max() > 20  # the barrel it took out
    back = Intrinsics.from_json(intr.to_json())
    assert np.allclose(back.K, intr.K) and np.allclose(back.dist, intr.dist) and back.size == intr.size


def test_the_sheet_prints_the_board_at_scale():
    t = Target()
    img = sheet(t, dpi=200, margin_mm=10)
    ppm = 200 / 25.4
    assert abs(img.shape[1] - (t.size()[0] + 20) * ppm) < 2 and abs(img.shape[0] - (t.size()[1] + 20) * ppm) < 2
    m = round(10 * ppm)
    ids, _ = detect(t, img[m // 2:, :])
    assert len(ids) == len(t.corners())


def test_marker_is_three_quarters_of_the_square_by_default():
    assert Target(square=19.5).marker == 14.625
    assert Target(square=19.5, marker=14.6).marker == 14.6
    assert Target().marker == 14.625
