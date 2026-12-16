"""Plate cutting drawing (twin/drawing.py): profile extraction, the PDF read back
by an independent parser (pypdf + dense Bézier sampling), the hand-made
drawing of the CAD plate reproduced, and the build's drawing
(cad/out/moving_plate.pdf, `npm run build`) against the design."""

import json
from pathlib import Path

import numpy as np
import pytest
from build123d import Align, Box, Cylinder, Pos
from pypdf import PdfReader

from twin.drawing import MARGIN, PLATE_STEP, ROTATE_DEG, drawing, MIN_WEB, pdf, profile, write
from twin.mating import hole_radius
from twin.step_parts import Part

ROOT = Path(__file__).resolve().parent.parent
HAND_MADE = ROOT / "tests" / "fixtures" / "cad_plate_220mm.pdf"  # the user's drawing of the CAD plate
MM_PER_PT = 25.4 / 72
BUILT_PDF = PLATE_STEP.with_suffix(".pdf")


def read(path: Path) -> tuple[float, list[dict]]:
    """Page side (mm) and every stroked path, in file order, as a circle:
    center (page-centered, mm) and radius from its on-curve points, the
    largest radial error of the curve sampled densely, and whether it is closed."""
    page = PdfReader(path).pages[0]
    w, h = float(page.mediabox.width) * MM_PER_PT, float(page.mediabox.height) * MM_PER_PT
    assert w == pytest.approx(h)
    contents = page.get_contents()
    assert contents is not None
    ops = contents.get_data().decode("latin1")
    assert " cm" not in ops.replace("1 0 0 1 0 0 cm", "")  # coordinates are page coordinates
    out, nums, segs, closed = [], [], [], False
    for tok in ops.split():
        if tok in ("m", "c"):
            v = np.array(nums[-2 if tok == "m" else -6 :]).reshape(-1, 2) * MM_PER_PT
            segs.append(v if tok == "m" else np.vstack([segs[-1][-1:], v]))
            nums = []
        elif tok == "S":
            on = np.array([seg[-1] for seg in segs])
            c = on.mean(0) if not np.allclose(on[0], on[-1]) else on[1:].mean(0)
            r = np.linalg.norm(on - c, axis=1).mean()
            t = np.linspace(0, 1, 64)[:, None]
            curve = np.vstack(
                [
                    (1 - t) ** 3 * p[0] + 3 * (1 - t) ** 2 * t * p[1] + 3 * (1 - t) * t**2 * p[2] + t**3 * p[3]
                    for p in segs[1:]
                ]
            )
            out.append(
                {"c": c - w / 2, "r": r, "err": np.abs(np.linalg.norm(curve - c, axis=1) - r).max(), "closed": closed}
            )
            segs, nums, closed = [], [], False
        elif tok == "h":
            closed = True
        else:
            try:
                nums.append(float(tok))
            except ValueError:
                nums = []
    return w, out


def plate(holes, R=50.0, t=6.0):
    p = Pos(0, 0, 10) * Cylinder(R, t, align=(Align.CENTER, Align.CENTER, Align.MIN))
    for x, y, r in holes:
        p -= Pos(x, y, 10) * Cylinder(r, t, align=(Align.CENTER, Align.CENTER, Align.MIN))
    return p.solids()[0]


HOLES = [[10.0, 20.0, 1.8], [-30.0, 5.0, 2.5], [0.0, -40.0, 1.8]]


def test_profile_of_a_flat_plate():
    p = profile(plate(HOLES))
    assert p["thickness"] == pytest.approx(6.0)
    assert p["outline"] == pytest.approx([0, 0, 50])
    got = sorted(map(tuple, np.round(p["holes"], 9)))
    assert got == pytest.approx(sorted(map(tuple, HOLES)))


@pytest.mark.parametrize(
    "cut, gate",
    [
        (
            Pos(10, 20, 13) * Cylinder(1.8, 3, align=(Align.CENTER, Align.CENTER, Align.MIN)),
            "planar faces",
        ),  # blind hole
        (Pos(0, 0, 14) * Box(20, 20, 2, align=(Align.CENTER, Align.CENTER, Align.MIN)), "planar faces"),  # pocket
        (Pos(50, 0, 10) * Cylinder(4, 6, align=(Align.CENTER, Align.CENTER, Align.MIN)), "through-cut"),  # rim notch
    ],
)
def test_what_a_profile_cannot_describe_is_refused(cut, gate):
    solid = (plate([]) - cut).solids()[0]
    with pytest.raises(ValueError, match=gate):
        profile(solid)


def test_split_cylinder_faces_are_one_circle():
    """Closed faces split in two (seams, other CAD exports): same profile."""
    from build123d import Solid
    from OCP.ShapeUpgrade import ShapeUpgrade_ShapeDivideClosed
    from OCP.TopoDS import TopoDS

    div = ShapeUpgrade_ShapeDivideClosed(plate(HOLES).wrapped)
    div.SetNbSplitPoints(1)
    div.Perform()
    split = Solid(TopoDS.Solid(div.Result()))
    assert len(split.faces()) > len(plate(HOLES).faces())
    assert profile(split) == profile(plate(HOLES))


def test_concentric_and_odd_radii_are_kept():
    """A hole on the outline's axis is a hole, and radii are not rounded."""
    p = profile(plate([[0.0, 0.0, 5.0], [20.0, 0.0, 1.8125]], R=50.0004))
    assert p["outline"] == pytest.approx([0, 0, 50.0004], abs=1e-9)
    assert sorted(h[2] for h in p["holes"]) == pytest.approx([1.8125, 5.0], abs=1e-9)


W = MIN_WEB


@pytest.mark.parametrize(
    "holes, gate",
    [
        ([[50 - 1.8 - W + 0.1, 0.0, 1.8]], "to the rim"),
        ([[0.0, 0.0, 1.8], [3.6 + W - 0.1, 0.0, 1.8]], "apart"),
    ],
)
def test_thin_webs_are_refused(holes, gate):
    with pytest.raises(ValueError, match=gate):
        profile(plate(holes))


@pytest.mark.parametrize("holes", [[[50 - 1.8 - W - 0.1, 0.0, 1.8]], [[0.0, 0.0, 1.8], [3.6 + W + 0.1, 0.0, 1.8]]])
def test_webs_just_thick_enough_pass(holes):
    assert len(profile(plate(holes))["holes"]) == len(holes)


def test_pdf_is_true_to_scale(tmp_path):
    p = profile(plate(HOLES))
    f = tmp_path / "p.pdf"
    f.write_bytes(pdf(drawing(p, rotate=30.0)))
    side, got = read(f)
    assert side == pytest.approx(2 * (50 + MARGIN))
    a = np.radians(30)
    rot = np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]])
    want = [(np.zeros(2), 50.0)] + [(rot @ np.array(h[:2]), h[2]) for h in HOLES]
    assert len(got) == len(want) and all(g["closed"] for g in got)
    assert got[-1]["r"] == pytest.approx(50.0) and all(g["r"] < 50 for g in got[:-1])  # holes first, outline last
    drawn = set()
    for c, r in want:  # every circle drawn exactly once
        k = min(range(len(got)), key=lambda i: np.linalg.norm(got[i]["c"] - c))
        assert np.linalg.norm(got[k]["c"] - c) < 1e-3 and abs(got[k]["r"] - r) < 1e-3
        assert got[k]["err"] < 1e-5 * r + 1e-4  # the drawn curve, not just its anchors, is the circle
        drawn.add(k)
    assert len(drawn) == len(want)


@pytest.fixture(scope="module")
def cad(cad_parts, cad_catalog):
    """The CAD's moving plate, of the session's CAD model (conftest.py): the main STEP's solid, as loaded there."""
    names = cad_catalog["parts"]
    return next(p for p in cad_parts if names[p.id]["name"] == "platform/moving_plate")


def test_the_hole_radius_is_the_cads_one():
    """A designed plate's holes are cut at the CAD plate's radius (twin/plate.py), refused unless all agree."""
    at = lambda holes: Part((0,), ("plate",), plate(holes), None)
    assert hole_radius(at([[10.0, 20.0, 1.7], [0.0, -40.0, 1.7]])) == 1.7
    for odd in ([[10.0, 20.0, 1.8], [0.0, -40.0, 1.6]], [[10.0, 20.0, 3.0]]):  # two radii; none ≤ 2 mm
        with pytest.raises(ValueError, match="one radius"):
            hole_radius(at(odd))


def test_reproduces_the_hand_made_drawing_of_the_cad_plate(tmp_path, cad):
    assert hole_radius(cad) == 1.8  # M3 clearance
    f = tmp_path / "cad.pdf"
    write(cad.solid, f)
    (_, mine), (_, theirs) = read(f), read(HAND_MADE)
    assert len(mine) == len(theirs) == 19
    for g in theirs:
        m = min(mine, key=lambda k: np.linalg.norm(k["c"] - g["c"]))
        assert np.linalg.norm(m["c"] - g["c"]) < 1e-3 and abs(m["r"] - g["r"]) < 1e-3


def test_the_built_drawing_is_the_design(cad):
    """What goes to the cutter: holes first, the design's disk last; every
    hole at the built rig's bolting position (turned into the drawing frame),
    six triangles with centroids at r on the pair axes ± β."""
    design = json.loads((ROOT / "cad" / "plate_design.json").read_text())
    rig = json.loads((ROOT / "web" / "assets" / "rig.json").read_text())
    assert BUILT_PDF.exists(), f"{BUILT_PDF} missing: `npm run build` (it is written with cad/plate_design.json)"
    side, got = read(BUILT_PDF)
    assert all(g["closed"] for g in got)
    assert side == pytest.approx(2 * (design["radius"] + MARGIN), abs=1e-3)
    *holes, outline = got
    assert outline["r"] == pytest.approx(design["radius"], abs=1e-4) and np.linalg.norm(outline["c"]) < 1e-4
    assert len(holes) == 18 and all(h["r"] == pytest.approx(hole_radius(cad), abs=1e-4) for h in holes)
    a = np.radians(ROTATE_DEG)
    rot = np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]])
    pairs = [p + ROTATE_DEG for p in rig["platform"]["pairs"]]
    at = np.array([h["c"] for h in holes])
    for g in rig["legs"]:
        tri = np.array(g["plate_holes"])[:, :2] @ rot.T
        d = np.linalg.norm(at[:, None] - tri[None], axis=2)
        assert d.min(0).max() < 1e-3  # each of the leg's holes is drawn
        c = tri.mean(0)
        az = np.degrees(np.arctan2(c[1], c[0]))
        off = min(abs((az - p + 180) % 360 - 180) for p in pairs)
        assert np.hypot(*c) == pytest.approx(design["r"], abs=1e-6) and off == pytest.approx(design["beta"], abs=1e-6)
