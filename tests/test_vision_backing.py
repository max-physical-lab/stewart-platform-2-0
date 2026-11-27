"""vision/backing.py, vision/cutpdf.py: the backing disc located by one hole and one slot over the seats' M3 heads, the rest clear;
the seats' shadow on the board; the cut drawing and the A4 sheet."""

import re

import numpy as np

from vision import backing as B
from vision.cutpdf import pdf
from vision.target import Target, nominal


def test_the_backing_locates_on_one_head_orients_on_another_and_clears_the_rest(rig_json):
    h = B.holes(rig_json)
    prof = B.profile(rig_json)
    a, b = B.anchors(rig_json)
    assert len(h) == 18 and len(prof["holes"]) == 17 and len(prof["slots"]) == 1
    loc, (sx, sy, w, length, ang) = prof["holes"][0], prof["slots"][0]
    assert np.allclose(loc[:2], h[a]) and 2 * loc[2] == B.HEAD_D + B.FIT and w == B.HEAD_D + B.FIT
    assert np.allclose([sx, sy], h[b]) and length == w + B.SLOT_FREE
    d = h[a] - h[b]
    assert abs(np.sin(ang - np.arctan2(d[1], d[0]))) < 1e-12  # free toward the locating head: only the turn is held
    assert np.linalg.norm(d) > 150  # the lever on the turn: the fit's 0.05 mm is < 0.02°
    clear = [c for c in prof["holes"][1:]]
    assert all(2 * c[2] == B.HEAD_D + B.CLEAR for c in clear)
    R = prof["outline"][2]
    assert R == rig_json["platform"]["radius"] - B.RIM and all(np.hypot(c[0], c[1]) + c[2] < R - B.WEB_MIN for c in clear)


def test_the_seats_hide_the_ten_corners_the_home_view_shows_hidden(rig_json):
    from balance.camera import Camera
    cam = Camera(rig_json)
    local = nominal(Target(), cam.plate_top, cam.plate_t)
    hid = B.hidden(rig_json, local)
    # docs/process/113 (the camera's own view at home), corner by corner: these 10, all in the −30° and −150° seat groups
    want = {(x, y) for x in (-98, -78, 78, 98) for y in (-68, -49)} | {(-98, -29), (98, -29)}
    assert {(int(round(x)), int(round(y))) for x, y in local[hid, :2]} == want


def test_the_cut_drawing_is_one_page_of_closed_paths(tmp_path):
    out = pdf([[0.0, 10.0, 3.0], [20.0, 0.0, 3.5]], [[-30.0, 0.0, 5.55, 7.55, 0.3]], [0.0, 0.0, 137.5])
    assert out.startswith(b"%PDF-1.4") and out.rstrip().endswith(b"%%EOF")
    assert len(re.findall(rb"\bh S\b", out)) == 4  # two holes, a slot, the outline
    m = re.search(rb"/MediaBox \[0 0 ([\d.]+)", out)
    assert m
    side = float(m.group(1)) / (72 / 25.4)
    assert abs(side - 2 * (137.5 + 11.0)) < 1e-3  # 1:1, the plate drawing's margin


def test_the_sheet_fits_a4_with_its_cut_lines(rig_json, tmp_path):
    B.sheet_pdf(Target(), B.paper_cuts(rig_json), tmp_path / "sheet.pdf")
    head = (tmp_path / "sheet.pdf").read_bytes()[:4000]
    m = re.search(rb"/MediaBox \[\s*([\d.]+) ([\d.]+) ([\d.]+) ([\d.]+)", head)
    assert m
    box = [float(v) for v in m.groups()]
    assert abs(box[2] / (72 / 25.4) - 297) < 0.5 and abs(box[3] / (72 / 25.4) - 210) < 0.5
