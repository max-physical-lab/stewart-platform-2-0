"""Cutting drawing of the moving plate: its profile (outline and through-holes)
as a 1:1 PDF, in the format of the hand-made drawing of the CAD plate (Ø220,
tests/fixtures/cad_plate_220mm.pdf): hairline circles only, no text, square page.

    uv run python -m twin.drawing [plate.step] [-o out.pdf]

Default input: cad/out/moving_plate.step (the designed plate, written by the
build, which also writes this drawing next to it). The plate must be a disk of
constant thickness with straight through-holes; anything a 2D profile cannot
describe (a pocket, a chamfer, a blind or partial hole) is refused.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
from build123d import GeomType, Solid, import_step

from .features import cylinder_axes

ROOT = Path(__file__).resolve().parent.parent
PLATE_STEP = ROOT / "cad" / "out" / "moving_plate.step"
# Drawing frame = plate frame turned by this about the plate center: the view
# of the hand-made CAD plate drawing (one pair axis at 180°), so drawings of
# different designs overlay. The plate is 3-fold symmetric (-30 ≡ 90 ≡ 210).
ROTATE_DEG = -30.0
MARGIN = 11.0  # mm of page around the outline (11.05 in the hand-made drawing)
LINE = 0.1  # mm stroke, hairline
PT = 72 / 25.4  # PDF points per mm
ARCS = 8  # cubic Béziers per circle: radial error 4e-6 R (4 arcs: 2.7e-4 R, 0.04 mm on R 137)
TOL = 1e-6  # mm, mm²: modeling tolerance of the checks below


def profile(solid: Solid) -> dict:
    """{"outline": [x, y, R], "holes": [[x, y, r], ...], "thickness": t} (mm,
    plate coordinates, holes sorted by azimuth about the outline center)."""
    faces = solid.faces()
    odd = sorted({str(f.geom_type) for f in faces} - {str(GeomType.PLANE), str(GeomType.CYLINDER)})
    if odd:
        raise ValueError(f"plate has {odd} faces: not a flat profile")
    planes = [f for f in faces if f.geom_type == GeomType.PLANE]
    normals = [f.normal_at(f.center()) for f in planes]
    if len(planes) != 2 or any(abs(abs(n.Z) - 1) > TOL for n in normals):
        raise ValueError(f"plate has {len(planes)} planar faces: want a top and a bottom normal to z")
    bottom, top = sorted(planes, key=lambda f: f.center().Z)
    t = top.center().Z - bottom.center().Z
    circles = []
    for g in cylinder_axes(solid, min_area=0.0):
        if abs(abs(g["dir"][2]) - 1) > TOL or len(g["radii"]) != 1:
            raise ValueError(f"cylinder {g} is not a straight hole or rim along z")
        r = g["radii"][0]
        if abs(g["area"] - 2 * np.pi * r * t) > 1e-6 * g["area"]:
            raise ValueError(f"cylinder r {r} at {g['foot'][:2]}: area {g['area']:.4f}, not a full through-cut")
        circles.append([g["foot"][0], g["foot"][1], r])
    circles.sort(key=lambda c: -c[2])
    outline, holes = circles[0], circles[1:]
    c = np.array(outline[:2])
    for h in holes:
        if np.hypot(h[0] - c[0], h[1] - c[1]) + h[2] > outline[2] - TOL:
            raise ValueError(f"hole {h} reaches the outline {outline}")
    area = np.pi * (outline[2] ** 2 - sum(h[2] ** 2 for h in holes))
    for f in (top, bottom):  # nothing else cut through or into the faces
        if abs(f.area - area) > 1e-6 * area:
            raise ValueError(f"face area {f.area:.4f} != profile area {area:.4f}: features beyond the profile")
    holes.sort(key=lambda h: np.arctan2(h[1] - c[1], h[0] - c[0]))
    return {"outline": outline, "holes": holes, "thickness": t}


def drawing(prof: dict, rotate: float = ROTATE_DEG) -> list[list[float]]:
    """Circles [x, y, r] in the drawing frame: centered on the outline, turned."""
    c = np.array(prof["outline"][:2])
    a = np.radians(rotate)
    rot = np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]])
    return [[*(rot @ (np.array(k[:2]) - c)), k[2]] for k in [prof["outline"], *prof["holes"]]]


def _circle(x: float, y: float, r: float) -> str:
    th = np.linspace(0, 2 * np.pi, ARCS + 1)
    k = 4 / 3 * np.tan(np.pi / (2 * ARCS)) * r  # handle length of one arc

    def pt(a: float, d: float = 0.0) -> tuple:  # on the circle at angle a, then d along its tangent
        return x + r * np.cos(a) - d * np.sin(a), y + r * np.sin(a) + d * np.cos(a)

    ops = [f"{pt(0)[0] * PT:.4f} {pt(0)[1] * PT:.4f} m"]
    for a0, a1 in zip(th[:-1], th[1:]):
        ops.append(" ".join(f"{v * PT:.4f}" for v in (*pt(a0, k), *pt(a1, -k), *pt(a1))) + " c")
    return "\n".join(ops) + "\nS"


def pdf(circles: list[list[float]], margin: float = MARGIN) -> bytes:
    """One-page 1:1 PDF of the circles (drawing frame, mm), page centered on the origin."""
    side = 2 * (max(np.hypot(x, y) + r for x, y, r in circles) + margin)
    body = "\n".join([f"{LINE * PT:.6f} w"] + [_circle(x + side / 2, y + side / 2, r) for x, y, r in circles])
    s = f"{side * PT:.4f}"
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {s} {s}] /Contents 4 0 R /Resources << >> >>".encode(),
            b"<< /Length %d >>\nstream\n%s\nendstream" % (len(body.encode()), body.encode())]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (i, o)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out)


def write(solid: Solid, path: Path, rotate: float = ROTATE_DEG) -> dict:
    prof = profile(solid)
    path.write_bytes(pdf(drawing(prof, rotate)))
    return prof


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("step", nargs="?", type=Path, default=PLATE_STEP)
    ap.add_argument("-o", "--out", type=Path)
    ap.add_argument("--rotate", type=float, default=ROTATE_DEG, help="drawing turn (deg) about the plate center")
    a = ap.parse_args(argv)
    solids = import_step(str(a.step)).solids()
    if len(solids) != 1:
        raise ValueError(f"{a.step}: {len(solids)} solids, want the plate alone")
    out = a.out or a.step.with_suffix(".pdf")
    prof = write(solids[0], out, a.rotate)
    print(f"Ø{2 * prof['outline'][2]:g} x {prof['thickness']:g} mm, {len(prof['holes'])} holes "
          f"Ø{sorted({2 * h[2] for h in prof['holes']})} -> {out}")


if __name__ == "__main__":
    main()
