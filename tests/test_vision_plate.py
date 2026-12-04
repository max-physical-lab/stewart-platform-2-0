"""vision/plate.py: the calibration plate's outline and holes against cad/calibration_plate.step, the printed squares and valid corners,
the vector artwork against the raster it is sampled as, and the plate's board found on rendered views (vision/boardsynth.py)."""

import re
from pathlib import Path

import cv2
import numpy as np

from hw.camera import Camera
from vision import plate as P
from vision.boardsynth import render
from vision.target import Target, detect

STEP = Path(__file__).resolve().parent.parent / "cad" / "calibration_plate.step"


def _step_circles() -> list[tuple[float, float, float]]:
    """(radius, x, y) of every full circle of the STEP's top face (z = 195), read from its text: CIRCLE -> AXIS2_PLACEMENT_3D -> CARTESIAN_POINT."""
    txt = STEP.read_text()
    ent = dict(re.findall(r"^#(\d+)=(.*?);$", txt, re.M))
    out = set()
    for body in ent.values():
        m = re.match(r"CIRCLE\('',#(\d+),([\d.]+)\)", body)
        if not m:
            continue
        axis = re.match(r"AXIS2_PLACEMENT_3D\('',#(\d+),", ent[m.group(1)])
        assert axis
        point = re.search(r"\(([-\d.,E+]*)\)\)$", ent[axis.group(1)])  # the placement's CARTESIAN_POINT
        assert point
        c = [float(v) for v in point.group(1).split(",")]
        if abs(c[2] - 195.0) < 1e-6:
            out.add((float(m.group(2)), round(c[0], 3), round(c[1], 3)))
    return sorted(out)


def test_the_outline_and_holes_are_the_step(rig_json):
    circles = _step_circles()
    assert (P.PLATE_R, 0.0, 0.0) in circles
    step_holes = np.array([[x, y] for r, x, y in circles if r == P.HOLE_D / 2])
    assert len(step_holes) == 6
    c = np.asarray(rig_json["platform"]["center"], float)[:2]
    h = np.array([np.asarray(p, float)[:2] - c for leg in rig_json["legs"] for p in leg["plate_holes"]]).reshape(-1, 3, 2)  # the seats' screw holes, three a leg
    mine = h[np.arange(6), np.hypot(h[..., 0], h[..., 1]).argmin(1)]  # each leg's innermost seat hole
    assert np.abs(np.sort(P.HOLES, 0) - np.sort(step_holes, 0)).max() < 0.002  # the constants are the STEP's
    d = np.linalg.norm(mine[:, None] - step_holes[None], axis=2)
    assert d.min(1).max() < 0.01 and d.min(0).max() < 0.01  # the rig's innermost seat holes are the plate's six holes
    # the flats: three chords 120° apart, each end on the R125 circle (STEP: (±57.138, 111.177) and its turns)
    half = np.sqrt(P.PLATE_R**2 - P.FLAT_D**2)
    assert abs(half - 57.138086846) < 1e-6
    for a in P.FLAT_ANGLES:
        n = np.array([np.cos(np.radians(a)), np.sin(np.radians(a))])
        assert abs(np.hypot(*(n * P.FLAT_D + np.array([-n[1], n[0]]) * half)) - P.PLATE_R) < 1e-9


def test_the_squares_printed_fit_the_plate_and_clear_the_holes():
    hx, t = P.HOLES, P.PLATE_TARGET
    pr, v = P.printed(t), P.valid(t)
    nx, ny = t.squares
    assert pr.shape == (ny, nx) and v.shape == (ny - 1, nx - 1) and len(t.corners()) == v.size
    xy = t.corners() - t.size() / 2
    assert np.abs(xy).min() < 1e-9  # a grid corner at the plate's centre
    assert P.inside(xy[v.ravel()]).all()  # every valid corner is inside the plate, clear of the rim and the holes
    # a hole is never inked: no printed square has a corner closer than HOLE_KEEP to one
    for h in hx:
        for j, i in zip(*np.nonzero(pr), strict=True):
            sq = np.array([[i, j], [i + 1, j], [i, j + 1], [i + 1, j + 1]]) * t.square - t.size() / 2
            assert np.linalg.norm(sq - h, axis=1).min() >= P.HOLE_KEEP - 1e-9
    assert 130 <= v.sum() <= 160 and pr.sum() > 150  # (144 at 15 mm squares)


def test_the_marker_ids_fit_the_dictionary_and_a_square_too_small_is_refused():
    d = cv2.aruco.getPredefinedDictionary(P.DICT)
    n = P.PLATE_TARGET.squares[0]
    assert n * n // 2 <= len(d.bytesList) and P.PLATE_TARGET.marker == P.MARKER_RATIO * P.SQUARE
    try:
        P.plate_target(8.0)
    except ValueError:
        return
    raise AssertionError("8 mm squares need more ids than 4x4_250 has")


def test_the_vector_artwork_is_the_raster_it_is_sampled_as():
    t = P.PLATE_TARGET
    ppm = 8.0
    tex = P.texture(t, ppm)
    h, w = tex.shape
    img = np.full((h, w), 255, np.uint8)
    half = t.size() / 2
    for x, y, rw, rh in P.ink(t):  # the rectangles, drawn at the pixel grid of the raster
        x0, y0 = int(round((x + half[0]) * ppm)), int(round((y + half[1]) * ppm))
        x1, y1 = int(round((x + rw + half[0]) * ppm)), int(round((y + rh + half[1]) * ppm))
        img[y0:y1, x0:x1] = 0
    diff = img != tex
    assert diff.mean() < 0.01 and diff.sum() < 1.5 * (h + w) * 2 * 4, diff.mean()  # only the edges' rounding (bits' edges are fractions of a pixel)
    assert (tex[:60, :60] == 255).all() and (tex == 0).mean() > 0.2  # corners of the sheet blank; the rest inked
    s = P.svg(t)
    assert s.count("<rect") == len(P.ink(t)) and 'viewBox="-135 -135 270 270"' in s and "<path" not in s
    assert "<path" in P.svg(t, check=True) and re.search(r"A 125.0 125.0 0 0 1", P.outline_path())


def test_the_plates_board_is_found_to_a_tenth_of_a_pixel_on_rendered_views(rig_json):
    cam = Camera(rig_json)
    t = P.PLATE_TARGET
    v = P.valid(t).ravel()
    tex = P.texture(t)
    z0 = rig_json["camera"]["home_plate_top"]["z"] - cam.eye[2]
    for k, (rx, ry, rz, dx, dy, dz) in enumerate([(0, 0, 0, 0, 0, 0), (5, -4, 15, 8, -6, 12), (-6, 7, -18, -9, 5, -15)]):
        R = cv2.Rodrigues(np.radians([rx, ry, rz]))[0]  # the plate's turn (camera frame: x right, y down, z forward)
        t_cam = np.array([dx, dy, z0 + dz]) - R @ np.r_[t.size() / 2, 0]  # the plate's centre at (dx, dy, z)
        img = render(t, cam.K, np.zeros(5), R, t_cam, seed=k, tex=tex, texel=P.TEXEL)
        ids, px = detect(t, img)
        truth = cv2.projectPoints(np.column_stack([t.corners(), np.zeros(len(t.corners()))]), cv2.Rodrigues(R)[0], t_cam, cam.K, None)[0].reshape(-1, 2)
        want = v & (truth[:, 0] > 5) & (truth[:, 0] < cam.w - 5) & (truth[:, 1] > 5) & (truth[:, 1] < cam.h - 5)
        assert v[ids].all()  # `detect` drops the rim's corners with a square missing (0.12-0.2 px off, with them 0.18 rms)
        e = np.linalg.norm(px - truth[ids], axis=1)
        assert want.sum() > 100 and len(e) >= 0.9 * want.sum(), (k, len(e), want.sum())
        assert np.sqrt(np.mean(e**2)) < 0.07 and e.max() < 0.2, (k, np.sqrt(np.mean(e**2)), e.max())  # (0.025-0.05 px rms measured)


def test_a_target_without_the_plate_is_the_whole_board_and_the_flag_round_trips():
    from dataclasses import asdict

    assert Target().plate is False and Target(**asdict(P.PLATE_TARGET)) == P.PLATE_TARGET and P.PLATE_TARGET.plate
    old = asdict(Target())
    old.pop("plate")  # a stored target of before the flag
    assert Target(**old) == Target()


def test_the_a3_sheet_is_one_a3_page(tmp_path):
    out = tmp_path / "plate_a3.pdf"
    P.a3_pdf(P.PLATE_TARGET, out)
    data = out.read_bytes()
    assert data.startswith(b"%PDF") and data.count(b"/Type /Page\n") + data.count(b"/Type /Page ") >= 1
    box = re.search(rb"/MediaBox\s*\[\s*0 0 ([\d.]+) ([\d.]+)\s*\]", data)
    assert box and abs(float(box.group(1)) - 841.89) < 0.5 and abs(float(box.group(2)) - 1190.55) < 0.5
