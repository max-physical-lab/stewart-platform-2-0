"""vision/target.py `Markers` and vision/stickers.py's plate stickers: the target's rules (ids and size, no layout), the sticker ids against the
board's, the artwork against the rendered texture, and the stickers found on rendered views through the rig's camera (tests/boardsynth.py)."""

from pathlib import Path

import cv2
import numpy as np
import pytest

from hw.camera import Camera
from kin.crank import pose_rotation
from space.scene import home_pose
from tests.boardsynth import render
from vision import plate as P
from vision import stickers as S
from vision.target import MARKER_DICT, Markers, Target, detect, detector, marker_dictionary, nominal

RIM = tuple(
    (126.0 * np.cos(np.radians(a)), 126.0 * np.sin(np.radians(a))) for a in (0.0, 24.0, 156.0, 180.0, 240.0, 300.0)
)
"""A test world's sticker centres (mm, plate frame): the rim, as the bench stuck them first. The code knows no place; a render needs one."""
AT = RIM + ((60.0, 65.0), (-60.0, 65.0), (-75.0, -45.0), (75.0, -45.0))

BOARD_IDS = range(162)  # the plate's ChArUco markers (vision/plate.py plate_target: 289 corners, 18 × 18 squares)


def _bits(mid: int) -> np.ndarray:
    d = cv2.aruco.getPredefinedDictionary(S.STICKERS.dictionary)
    return (cv2.aruco.generateImageMarker(d, mid, 6)[1:5, 1:5] // 255).astype(
        int
    )  # the 4 × 4 inner modules, 1 px a module


def _apart(a: int, b: int) -> int:
    """The Hamming distance between two markers' codes, the nearest of the four ways one can be turned to the other (a marker is read turned)."""
    return min(int((_bits(a) != np.rot90(_bits(b), k)).sum()) for k in range(4))


def sticker_frame(cam: Camera, markers: Markers, pose, seed=0, blur=0.7, noise=2.0, at=AT):
    """What the camera sees of the stickers stuck square at `at` on a plate at `pose` (x, y, z mm, roll, pitch, yaw deg): (the gray frame, the truth
    pixels of every corner, OpenCV's convention). The texture's origin is the plate-frame corner (−140, −140): the board frame of `render`."""
    R = pose_rotation(*pose[3:])
    z = float(nominal(markers, cam.plate_top, cam.plate_t)[0, 2])
    t = cam.center + pose[:3] + R @ np.array([-140.0, -140.0, z]) - cam.eye
    K = np.array(
        [[cam.f, 0, cam.cx - 0.5], [0, cam.f, cam.cy - 0.5], [0, 0, 1.0]]
    )  # OpenCV's pixel i is centred on i: the model's centre is w/2
    img = render(
        markers,
        K,
        np.zeros(5),
        R,
        t,
        size=(cam.w, cam.h),
        blur=blur,
        noise=noise,
        tex=S.sticker_texture(markers, at, 20.0),
        texel=20.0,
        seed=seed,
    )
    q = np.column_stack([S.squares(markers, at), np.full(4 * len(markers.ids), z)])
    v = cam.center + pose[:3] + q @ R.T - cam.eye
    return img, np.column_stack([cam.cx + cam.f * v[:, 0] / v[:, 2], cam.cy + cam.f * v[:, 1] / v[:, 2]]) - 0.5


def test_a_marker_set_is_what_is_printed_and_knows_no_place():
    m = Markers((7, 9), 12.0)
    assert (
        (m.corners() == 0).all() and m.corners().shape == (8, 2) and m.usable().all()
    )  # no layout: every corner's place is the fitted map
    assert (nominal(m, 43.0, 6.0)[:, 2] == 37.0).all()  # stuck under the 6 mm plate: its underside
    c = S.squares(m, ((10.0, 20.0), (-30.0, 5.0)))  # (a render's world)
    assert (c[0] == [4.0, 14.0]).all() and (
        c[2] == [16.0, 26.0]
    ).all()  # corner 0 the top-left (x right, y down), 2 the bottom-right
    for bad in (lambda: Markers((7, 7), 12.0), lambda: Markers((), 12.0), lambda: Markers((7,), 0.0)):
        with pytest.raises(ValueError, match="markers"):
            bad()


def test_the_sticker_ids_are_far_from_every_board_id_and_from_each_other():
    ids = S.STICKER_IDS
    assert len(set(ids)) == len(ids) == 10 and not set(ids) & set(BOARD_IDS)
    assert (
        min(_apart(a, b) for a in ids for b in BOARD_IDS) >= 3
    )  # a board marker seen badly is not read as a sticker, nor the reverse
    assert min(_apart(a, b) for i, a in enumerate(ids) for b in ids[i + 1 :]) >= 4
    assert min(_apart(a, b) for i, a in enumerate(ids[:6]) for b in ids[i + 1 : 6]) >= 5
    assert (
        min(int((_bits(a) != np.rot90(_bits(a), k)).sum()) for a in ids for k in (1, 2, 3)) >= 8
    )  # no marker reads as itself turned: its corner 0 is never in doubt
    d = marker_dictionary(S.STICKERS)  # and the detector's dictionary holds exactly these, in this order
    assert d.bytesList.shape[0] == len(ids) and all(
        (d.bytesList[i] == cv2.aruco.getPredefinedDictionary(MARKER_DICT).bytesList[mid]).all()
        for i, mid in enumerate(ids)
    )


def test_the_artwork_is_the_texture_and_reads_at_its_corners():
    m = S.STICKERS
    ink = np.zeros((560, 560), np.uint8)  # the vector artwork as raster, 2 px a mm
    for x, y, w, h in S.sticker_ink(m, AT):
        ink[
            int(round((y + 140) * 2)) : int(round((y + h + 140) * 2)),
            int(round((x + 140) * 2)) : int(round((x + w + 140) * 2)),
        ] = 255
    tex = S.sticker_texture(m, AT, 2.0)
    assert tex.shape == ink.shape and ((tex == 0) == (ink == 255)).all()  # the black is the artwork's, no more, no less
    w = S.sticker_w(m)
    assert w == pytest.approx(m.side * 8 / 6)  # one module of white round a 4 × 4 marker with its border (6 modules)
    # and the texture read by the detector, flat and head on at the camera's scale (4 px/mm: a 12 mm marker is 48 px, its module 8): 24 corners at the design
    ppm = 4.0
    ids, px = detect(m, S.sticker_texture(m, AT, ppm))
    assert list(ids) == list(range(4 * len(m.ids)))
    assert (
        np.abs(px - ((S.squares(m, AT) + 140.0) * ppm - 0.5)[ids]).max() < 0.6
    )  # (half a texel of the raster's rounding, and the detector's own)


def test_a_marker_found_twice_is_kept_once_by_its_larger_quad():
    """At 20 px/mm the module (40 px) is wider than the 33 px threshold window, so a marker's black border thresholds to two contours; the detector
    reports some markers twice (the border's edge, 240 px, and an inner one, 208 px). One marker, one set of four corners: the border's."""
    m = S.STICKERS
    tex = S.sticker_texture(m, AT, 20.0)
    raw = detector(m).detectMarkers(tex)[1].ravel().tolist()
    twice = np.array(sorted({int(i) for i in raw if raw.count(i) > 1}), int)
    assert len(twice)  # (the premise: this texture does it)
    ids, px = detect(m, tex)
    assert list(ids) == list(range(4 * len(m.ids)))  # each marker once, whatever the detector said
    side = np.linalg.norm(px.reshape(len(m.ids), 4, 2) - np.roll(px.reshape(len(m.ids), 4, 2), -1, axis=1), axis=-1)
    assert np.abs(side[twice] - m.side * 20.0).max() < 1.5  # and the border's edge where it had two to choose from


@pytest.fixture(scope="module")
def cam(rig_json):
    return Camera(rig_json)


def test_every_sticker_is_found_at_home_to_a_fraction_of_a_pixel(cam):
    m = S.STICKERS
    img, truth = sticker_frame(cam, m, home_pose())
    ids, px = detect(m, img)
    assert list(ids) == list(range(4 * len(m.ids)))  # all ten, their corners in print order
    err = np.hypot(*(px - truth).T)
    assert np.median(err) < 0.4 and err.max() < 1.0, (
        err.max()
    )  # px (bench: p50 0.28, p95 0.47 over the slip hypotheses' poses)


@pytest.mark.parametrize(
    "seed, off", [(7, [5.8, 4.1, 1.3, 6.0, -6.1, -3.3]), (47, [-6.2, -1.7, -2.2, -9.1, -9.7, -7.6])]
)
def test_a_sticker_is_not_lost_to_its_own_white_square(cam, seed, off):
    """On clear acrylic the sticker's white square and the grey beside it make a second, outer quad round the marker, which does not decode: the
    marker must still be read. At these two poses of the bench all six are."""
    m = S.STICKERS
    img, _ = sticker_frame(cam, Markers(m.ids[:6], m.side), home_pose() + np.asarray(off), seed, at=RIM)
    ids, _ = detect(m, img)
    assert sorted({int(i) // 4 for i in ids}) == list(range(6))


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


def test_the_sheet_is_written(tmp_path):
    S.stickers_pdf(S.STICKERS, tmp_path / "s.pdf", 0.975)
    assert (tmp_path / "s.pdf").stat().st_size > 2000


def test_stickers_against_a_bright_surround_are_read_where_the_boards_threshold_loses_them():
    """#1081: the board's single threshold window (33 px, constant 2) lost half the stickers on the bench (felix's 13 live frames, 12-14: 31 read
    against 62). The fixture is the bench's own: one sticker of each id from felix's camera that the stickers' detector reads and the board's does
    not, its paper only (the marker grown 1.25 about its centre, inside the white square), the rest a flat gray 200 (the bright ceiling through the
    acrylic, where the loss shows)."""
    img = cv2.imread(str(Path(__file__).parent / "fixtures" / "stickers_bright.png"), cv2.IMREAD_GRAYSCALE)
    assert img is not None
    ids, _ = detect(S.STICKERS, img)
    assert sorted({int(i) // 4 for i in ids}) == list(range(6))
    params = detector(Target()).getDetectorParameters()  # the board's
    params.minMarkerDistanceRate = 0.0  # (as the stickers' detector: only the threshold differs)
    board = cv2.aruco.ArucoDetector(marker_dictionary(S.STICKERS), params)
    assert board.detectMarkers(img)[1] is None  # (the premise: with the board's threshold, not one of the six)


@pytest.fixture(scope="module")
def dim_ring_frame():
    """felix's camd frame of the ten stickers on the 12-21 bench (the hub's /api/camera/snap, a JPEG at quality 90 with its "0 corners" caption; light 1.0,
    plate at x 1.2 y −1.5 z 24.6 mm, pitch −6°, a tennis ball on it): the paper of each sticker reads gray 60–100 where the plate's light ring behind it
    reads 185, the black 0–25. Seven stickers are whole in the frame (ids index 1, 2, 5–9); the two at the bottom edge are cut by it and the last
    (index 0) is joined to a dark structure along two sides (read only at half size). The detector of #1081 read two (index 6 and 7), the half-size frame none (#1661)."""
    img = cv2.imread(str(Path(__file__).parent / "fixtures" / "stickers_dim_ring.jpg"), cv2.IMREAD_GRAYSCALE)
    assert img is not None and img.shape == (960, 1280)
    return img


def test_stickers_on_a_dim_white_against_a_bright_ring_are_read_whole(dim_ring_frame):
    """The quiet zone is darker than the ring behind it, so a threshold of the neighbourhood's mean takes the zone for ink and the marker's own border
    is no contour: the detector got the zone's outer quad, whose bits are misaligned and do not decode (read from the border's quad, each of these
    has no bit wrong). Each sticker's corners are its black border's, not the zone's."""
    ids, px = detect(S.STICKERS, dim_ring_frame)
    assert sorted({int(i) // 4 for i in ids}) == [1, 2, 5, 6, 7, 8, 9]
    quads = px.reshape(-1, 4, 2)
    side = np.linalg.norm(quads - np.roll(quads, -1, axis=1), axis=-1)
    assert (
        side.min() > 40 and side.max() < 58
    )  # px: the border's edge, 6 modules of ~8 px (the zone's quad is 8 modules, 64 px)
    assert side.max() / side.min() < 1.3  # a square seen at an angle, no corner off its edge


def test_the_half_size_frame_of_the_idle_search_reads_the_dim_stickers_too(dim_ring_frame):
    """camd's idle search (vision/camd.py `targets`) detects on the frame at half size, a marker of ~25 px: six of the eight in view are read there (index 0 too)."""
    half = cv2.resize(dim_ring_frame, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
    ids, _ = detect(S.STICKERS, half)
    assert len({int(i) // 4 for i in ids} & {0, 1, 2, 5, 6, 7, 8, 9}) >= 5
