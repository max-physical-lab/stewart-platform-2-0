"""vision/target.py `Markers` and vision/stickers.py's six plate stickers: the target's rules, the sticker ids against the board's, the artwork against
the rendered texture, the stickers' placement against the plate, and the stickers found on rendered views through the rig's camera (vision/boardsynth.py)."""

from pathlib import Path

import cv2
import numpy as np
import pytest

from hw.camera import Camera
from kin.crank import pose_rotation
from space.scene import home_pose
from vision import plate as P
from vision import stickers as S
from vision.boardsynth import render
from vision.target import MARKER_DICT, Markers, Target, detect, detector, marker_dictionary, nominal

BOARD_IDS = range(162)  # the plate's ChArUco markers (vision/plate.py plate_target: 289 corners, 18 × 18 squares)


def _bits(mid: int) -> np.ndarray:
    d = cv2.aruco.getPredefinedDictionary(S.STICKERS.dictionary)
    return (cv2.aruco.generateImageMarker(d, mid, 6)[1:5, 1:5] // 255).astype(int)  # the 4 × 4 inner modules, 1 px a module


def _apart(a: int, b: int) -> int:
    """The Hamming distance between two markers' codes, the nearest of the four ways one can be turned to the other (a marker is read turned)."""
    return min(int((_bits(a) != np.rot90(_bits(b), k)).sum()) for k in range(4))


def sticker_frame(cam: Camera, markers: Markers, pose, seed=0, blur=0.7, noise=2.0):
    """What the camera sees of the stickers on a plate at `pose` (x, y, z mm, roll, pitch, yaw deg): (the gray frame, the truth pixels of every corner,
    OpenCV's convention). The texture's origin is the plate-frame corner (−140, −140): the board frame of `render`."""
    R = pose_rotation(*pose[3:])
    z = float(nominal(markers, cam.plate_top, cam.plate_t)[0, 2])
    t = cam.center + pose[:3] + R @ np.array([-140.0, -140.0, z]) - cam.eye
    K = np.array([[cam.f, 0, cam.cx - 0.5], [0, cam.f, cam.cy - 0.5], [0, 0, 1.0]])  # OpenCV's pixel i is centred on i: the model's centre is w/2
    img = render(markers, K, np.zeros(5), R, t, size=(cam.w, cam.h), blur=blur, noise=noise, tex=S.sticker_texture(markers, 20.0), texel=20.0, seed=seed)
    q = np.column_stack([markers.corners(), np.full(4 * len(markers.ids), z)])
    v = cam.center + pose[:3] + q @ R.T - cam.eye
    return img, np.column_stack([cam.cx + cam.f * v[:, 0] / v[:, 2], cam.cy + cam.f * v[:, 1] / v[:, 2]]) - 0.5


def test_a_marker_set_is_checked_and_lays_its_corners_in_print_order():
    m = Markers((7, 9), ((10.0, 20.0), (-30.0, 5.0)), 12.0)
    c = m.design_corners()
    assert c.shape == (8, 2) and (c[0] == [4.0, 14.0]).all() and (c[2] == [16.0, 26.0]).all()  # corner 0 the top-left (x right, y down), 2 the bottom-right
    assert (m.corners() == c).all() and m.usable().all() and len(nominal(m, 43.0, 6.0)) == 8
    assert (nominal(m, 43.0, 6.0)[:, 2] == 37.0).all()  # stuck under the 6 mm plate: its underside
    for bad in (lambda: Markers((7, 7), ((0, 0), (1, 1)), 12.0), lambda: Markers((7,), ((0, 0), (1, 1)), 12.0), lambda: Markers((7,), ((0, 0),), 0.0)):
        with pytest.raises(ValueError, match="markers"):
            bad()


def test_the_sticker_ids_are_far_from_every_board_id_and_from_each_other():
    ids = S.STICKER_IDS
    assert len(set(ids)) == len(ids) == 6 and not set(ids) & set(BOARD_IDS)
    assert min(_apart(a, b) for a in ids for b in BOARD_IDS) >= 3  # a board marker seen badly is not read as a sticker, nor the reverse
    assert min(_apart(a, b) for i, a in enumerate(ids) for b in ids[i + 1 :]) >= 5
    assert (
        min(int((_bits(a) != np.rot90(_bits(a), k)).sum()) for a in ids for k in (1, 2, 3)) >= 8
    )  # no marker reads as itself turned: its corner 0 is never in doubt
    d = marker_dictionary(S.STICKERS)  # and the detector's dictionary holds exactly these, in this order
    assert d.bytesList.shape[0] == 6 and all(
        (d.bytesList[i] == cv2.aruco.getPredefinedDictionary(MARKER_DICT).bytesList[mid]).all() for i, mid in enumerate(ids)
    )


def test_the_stickers_stand_on_the_plate_clear_of_the_brackets_and_the_artwork_is_the_texture():
    m = S.STICKERS
    assert S.sticker_clear(m)
    assert not S.sticker_clear(Markers(m.ids, tuple((x * 1.6, y * 1.6) for x, y in m.centers), m.side))  # past the rim and into the brackets
    ink = np.zeros((560, 560), np.uint8)  # the vector artwork as raster, 2 px a mm
    for x, y, w, h in S.sticker_ink(m):
        ink[int(round((y + 140) * 2)) : int(round((y + h + 140) * 2)), int(round((x + 140) * 2)) : int(round((x + w + 140) * 2))] = 255
    tex = S.sticker_texture(m, 2.0)
    assert tex.shape == ink.shape and ((tex == 0) == (ink == 255)).all()  # the black is the artwork's, no more, no less
    w = S.sticker_w(m)
    assert w == pytest.approx(m.side * 8 / 6)  # one module of white round a 4 × 4 marker with its border (6 modules)
    # and the texture read by the detector, flat and head on at the camera's scale (4 px/mm: a 12 mm marker is 48 px, its module 8): 24 corners at the design
    ppm = 4.0
    ids, px = detect(m, S.sticker_texture(m, ppm))
    assert list(ids) == list(range(24))
    assert np.abs(px - ((m.corners() + 140.0) * ppm - 0.5)[ids]).max() < 0.6  # (half a texel of the raster's rounding, and the detector's own)


def test_a_marker_found_twice_is_kept_once_by_its_larger_quad():
    """At 20 px/mm the module (40 px) is wider than the 33 px threshold window, so a marker's black border thresholds to two contours; the detector
    reports some markers twice (the border's edge, 240 px, and an inner one, 208 px). One marker, one set of four corners: the border's."""
    m = S.STICKERS
    tex = S.sticker_texture(m, 20.0)
    raw = detector(m).detectMarkers(tex)[1].ravel().tolist()
    twice = np.array(sorted({int(i) for i in raw if raw.count(i) > 1}), int)
    assert len(twice)  # (the premise: this texture does it)
    ids, px = detect(m, tex)
    assert list(ids) == list(range(24))  # each marker once, whatever the detector said
    side = np.linalg.norm(px.reshape(6, 4, 2) - np.roll(px.reshape(6, 4, 2), -1, axis=1), axis=-1)
    assert np.abs(side[twice] - m.side * 20.0).max() < 1.5  # and the border's edge where it had two to choose from


@pytest.fixture(scope="module")
def cam(rig_json):
    return Camera(rig_json)


def test_every_sticker_is_found_at_home_to_a_fraction_of_a_pixel(cam):
    m = S.STICKERS
    img, truth = sticker_frame(cam, m, home_pose())
    ids, px = detect(m, img)
    assert list(ids) == list(range(24))  # all six, their corners in print order
    err = np.hypot(*(px - truth).T)
    assert np.median(err) < 0.4 and err.max() < 1.0, err.max()  # px (bench: p50 0.28, p95 0.47 over the slip hypotheses' poses)


@pytest.mark.parametrize("seed, off", [(7, [5.8, 4.1, 1.3, 6.0, -6.1, -3.3]), (47, [-6.2, -1.7, -2.2, -9.1, -9.7, -7.6])])
def test_a_sticker_is_not_lost_to_its_own_white_square(cam, seed, off):
    """On clear acrylic the sticker's white square and the grey beside it make a second, outer quad round the marker; OpenCV's default
    `minMarkerDistanceRate` (merging near quads) keeps the bigger one, which does not decode: the marker is gone. At these two poses of the bench the
    default read 4 and 5 of 6; the detector of `Markers` reads all of them."""
    m = S.STICKERS
    img, _ = sticker_frame(cam, m, home_pose() + np.asarray(off), seed)
    ids, _ = detect(m, img)
    assert sorted({int(i) // 4 for i in ids}) == list(range(6))
    default = cv2.aruco.ArucoDetector(marker_dictionary(m), detector(m).getDetectorParameters())
    params = default.getDetectorParameters()
    params.minMarkerDistanceRate = cv2.aruco.DetectorParameters().minMarkerDistanceRate
    default.setDetectorParameters(params)
    assert len(default.detectMarkers(img)[0]) < 6  # (the premise: with OpenCV's own rate one is lost)


def test_a_board_is_no_sticker_and_a_sticker_no_board(cam):
    """The two targets share a dictionary and a plate; each finds only its own."""
    img, _ = sticker_frame(cam, S.STICKERS, np.zeros(6))
    assert len(detect(Target(), img)[0]) == 0  # the paper board's detector on a view of stickers
    board = P.plate_target()
    assert (
        len(
            detect(
                S.STICKERS,
                render(
                    board,
                    np.array([[cam.f, 0, cam.cx - 0.5], [0, cam.f, cam.cy - 0.5], [0, 0, 1.0]]),
                    np.zeros(5),
                    np.eye(3),
                    np.array([-135.0, -135.0, 141.0]),
                    size=(cam.w, cam.h),
                ),
            )[0]
        )
        == 0
    )


def test_the_sheet_and_the_diagram_are_written(tmp_path):
    S.stickers_pdf(S.STICKERS, tmp_path / "s.pdf", 0.975)
    assert (tmp_path / "s.pdf").stat().st_size > 2000
    d = S.stickers_check_png(S.STICKERS, ppm=3.0)
    assert d.shape == (870, 870, 3) and (d < 255).any() and cv2.imencode(".png", d)[0]


def test_stickers_against_a_bright_surround_are_read_where_the_boards_threshold_loses_them():
    """#1081: the board's single threshold window (33 px, constant 2) lost half the stickers on the bench (felix's 13 live frames, 12-14: 31 read
    against 62). The fixture is the bench's own: one sticker of each id from felix's camera that the stickers' detector reads and the board's does
    not, its paper only (the marker grown 1.25 about its centre, inside the white square), the rest a flat gray 200 (the bright ceiling through the
    acrylic, where the loss shows)."""
    img = cv2.imread(str(Path(__file__).parent / "fixtures" / "stickers_bright.png"), cv2.IMREAD_GRAYSCALE)
    ids, _ = detect(S.STICKERS, img)
    assert sorted({int(i) // 4 for i in ids}) == list(range(6))
    params = detector(Target()).getDetectorParameters()  # the board's
    params.minMarkerDistanceRate = 0.0  # (as the stickers' detector: only the threshold differs)
    board = cv2.aruco.ArucoDetector(marker_dictionary(S.STICKERS), params)
    assert board.detectMarkers(img)[1] is None  # (the premise: with the board's threshold, not one of the six)
