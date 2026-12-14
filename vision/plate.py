"""The calibration plate (cad/calibration_plate.step, the user's Shapr3D export 2026-12-04) and the ChArUco pattern printed on it.

**The plate.** A 1 mm sheet, Ø250 (R `PLATE_R`) with three flats `FLAT_D` = 111.18 mm from its centre, one per motor pair (the pair's two seats
sit beyond the flat, at plate angle 90°, 210°, 330°), and six Ø6 holes, one per seat, over the innermost of the seat's three M3 heads
(`HOLES`). It lies on the clear moving plate's top, the
camera looks up through the plate, so the print is on the sheet's **bottom face** (touching the moving plate: no air or sheet between the ink
and the 6 mm acrylic the camera model already refracts through, vision/target.py surface `top`). The artwork is the camera's view of that
face: plate-frame x to the right, y down (the camera's rig `right`/`up`), no mirroring. The seats are beyond the flats, so at home nothing
hides the plate from the camera (a ray cast through the rig's meshes, docs/process/477): only the field does (±141 × ±106 mm at the
plate's top); the plate reaches 19 mm past the field's top edge and 5 mm past its bottom one.

**The pattern, chosen by a synthetic bench** (pinhole camera of the rig, the board on the plate's top, OpenCV's ChArUco detector as
vision/target.py runs it; 1280×960, PSF σ 0.7 px, read noise 2 grey levels: the docs/hardware/camera.md default; and a hard case: σ 1.6 px,
noise 8, contrast 0.6; 14–20 poses of ±10 mm, z ±19 mm, tilt ±8°, yaw ±20°; the corners' error against the projected truth, the plate's pose
by PnP against the truth):
  * square: the detector is not what limits the sim (0.04 px rms, pose 0.001–0.005 mm), so the square is a trade of corner count against
    margin: 8–12 mm squares keep only 1–83 % of their corners in the hard case, 14–19.5 mm keep ≥ 86 %; the pose error is lowest at 15–16 mm.
    **15 mm**: 134 corners per frame against 68 for the old 19.5 mm board on the same plate; pose error 2–3× lower (nominal: 0.0008 mm laterally,
    0.0014 mm in depth, 0.0016° tilt, against 0.0023, 0.0034, 0.0028); in the hard case 1.7–1.9× lower.
  * marker ratio 0.65 (marker 9.75 mm): 0.5–0.6 give the purest corners (rms 0.030 against 0.036 px at 0.8) but lose 10–46 % of the corners in the
    hard case (yield 54–90 %); 0.8 costs accuracy (0.21–0.23 px hard); 0.65 keeps ≥ 90 % there at 0.14 px.
  * dictionary 4×4 (250): the markers are 40 px wide on the axis (module 6.6 px), so 4×4 reads as well as 5×5/6×6 above 14 mm and its codes are the
    farthest apart; 162 ids are needed. 8–10 mm squares want 4×4 too, and still fail.
  * turned by 15° (against pixel locking): no gain in corner error, a worse tilt: the grid stays square to the plate's frame (yaw 0).
  * detector parameters: the 33 px threshold window and constant 2 of vision/target.py `detector` are right for this marker size (windows of
    0.3/0.5/0.8 × the marker, constants 2 and 6, sub-pixel windows 3–12 px: yields within 5 %, rms equal), unchanged.
  * a layout fitted to the plate by D-optimal point selection (the Fisher information of the six pose parameters at equal N) gains ~1.7× in
    depth and tilt, nothing in position, and puts its points at the oblique, coarsest rim; the pose error is already 10² below the print's own
    (0.23 mm in-plane on the paper board: host/sense/board.py `map`). Not worth a detector and an id scheme of its own.
  * boardfit (host/cal/boardfit.py) at the 24 CAM_POSES, the corners the camera sees, the same 0.3 px σ: 1σ of the camera's eye 0.011 mm
    (0.014–0.016 on the old board), its turn 0.0026° (0.0037°), the board's place 0.0067 mm and 0.0029° (0.0091, 0.0039°): −27 %, ≈ 1/√(corner count).
  Unmeasured: the real lens's blur and noise (`vision.snap`); if the real frames are sharper than σ 0.8 px and quieter than 2 grey levels,
  a `SQUARE` of 12.0 (22×22 squares, 231 valid corners against 137; the same bench: 95 % yield at σ 1.2) is the next step; the print's own scale and flatness.

**The board.** 18 × 18 squares of 15 mm centred on a corner (the plate's centre is a corner of the grid; 270 mm covers the Ø250 plate), only the squares
whole inside the plate (`RIM` 1 mm from its edge, `HOLE_KEEP` from every hole) are printed; the rest of the sheet stays blank. A corner is
**valid** when its four squares are printed (ChArUco needs the saddle); the detector's `minMarkers = 2` keeps only corners between two seen
markers. Corner i is ChArUco id i, as everywhere (host/sense/marker.py); N is 289, 137 of them valid (168 squares printed; `HOLE_KEEP` clears the six holes), 134 of them in a home view's image (141 were detected on the layout before the hole clearance: docs/process/479).

    uv run python -m vision.plate [-o DIR] [--printer-scale 0.975]
        plate_art.svg     the print: black on nothing, mm, origin the plate's centre, x right, y down, the face the camera sees
        plate_check.svg / plate_check.png   the artwork with the plate's outline and holes, to look at (not for printing)
        plate_a3.pdf      A3 portrait, vector, 1:1: the artwork, grey cut lines, centre ticks, a 100 mm bar to measure the print
        stickers_a4.pdf / stickers_placement.png   the six plate-underside stickers (`STICKERS`, below) at 1:1 and where they go

**The stickers** (the plate tilted past the board's view; `Markers` in vision/target.py): six single ArUco markers on the moving plate's
underside, found when the board is not whole in the frame, their corners fitted once with the board on (host/cal/stickerfit.py). Chosen by a
synthetic bench (the rig's pinhole camera through the 6 mm acrylic, render → detect → the fitted corners → `boardhome.plate_pose` → legs; PSF σ 0.7 px, noise 2;
50 poses per slip set and 50 in the operating envelope; the fit from the 24 CAM_POSES board frames; the truth corners 0.5 mm shifted and 0.2 % scaled from the design):
  * size: 12 mm marker (16 mm sticker). Corner error p50/p95 0.28/0.47 px at 12 mm, 0.49/1.38 at 6 mm; at σ 1.6 px, noise 8 the 12 mm marker loses 0–3 of ~200
    visible, 8 mm 6–17 %. The detector is made with `minMarkerDistanceRate` 0 (the white square on clear acrylic makes twin quads; the default dropped 5–8 %).
  * place: at the rim, the user's choice (2026-12-14): `STICKER_R` 126 mm on the R140 moving plate, at `STICKER_ANGLES` 0/24/156/180/240/300°, clear of
    the six mounts (≥ 15 mm from any mount or leg mesh within 20 mm under the plate; 234/306° were 3.1 mm from a mount) and ≥ 3 mm inside the rim. A sticker
    hides the squares of 4–8 of the board's 137 valid corners (≥ 129 left; geomrec `MIN_SEEN` 110). Seen markers by an occlusion ray cast through the physics
    model's contact proxies (123 reachable of 247 poses: look poses z +0…+60 mm and slip sets): ≥ 2 in 83–98 %, ≥ 3 in 69–83 % (the old hexagon at the
    same radius 71–86 %; turned by 30° it lands on the mounts); all six unblocked at home and +10…+60 mm in z: home is the look pose. 80 mm saw ≥ 2 in
    99–100 % without occlusion; the rim costs visibility the recovery buys back by moving the plate, not precision.
  * end to end at 126 mm (render → detect → fit → pose → legs, 50 poses a set): fewer than 2 markers in 4–12 % (≥ 2 in 80 % at 0–10° of tilt, 92–95 % at
    10–45°), pose error p95 0.33–0.87 mm / 0.16–0.41° (max 1.53 mm / 0.72°), crank error p95 0.67–1.52°; the whole turn classified right in every pose
    read from ≥ 2 markers (one fine read 157.6° off in set C: fine 97.8 %).
  * the margin that matters is not noise but a systematic vision-vs-FK frame offset: the worst leg's crank moves 1.2/2.6/8 deg per mm of pose offset (p50/p95/max) and
    2.2/4.7/9.3 deg per degree of tilt or yaw, so 4.3 mm (p95) or 1.4 mm (worst) of unmodelled offset eats the 11.25°.
  * a ball over a sticker (home pose, 0–32 mm off its centre, pingpong/golf/tennis): found in 54/54, error p95 0.28 px against 0.29 clean.
  Unmeasured: the real lens's blur and noise; the mounts' real body under the plate (`BRACKET_R` is assumed; the ray cast uses contact proxies, not
  visual meshes); the stickers' print scale and the adhesive's thickness; the pose sets are small (≤ 247 poses).
"""

from __future__ import annotations

import argparse
from pathlib import Path

import cv2
import numpy as np

from core import paths

from .platemask import FLAT_ANGLES, FLAT_D, HOLE_D, HOLE_KEEP, HOLES, PLATE_R, RIM, inside, printed, valid  # noqa: F401 (the geometry's names, here too)
from .target import Markers, Target

SQUARE = 15.0  # mm: see the module docstring
MARKER_RATIO = 0.65
DICT = cv2.aruco.DICT_4X4_250
TEXEL = 10.0  # texture px per mm of `texture` (the simulator's and the tests')


def plate_target(square: float = SQUARE, design: float = SQUARE) -> Target:
    """The ChArUco board of the plate: even squares each way (a grid corner at the plate's centre), covering the disc.
    `design` is the square the layout was drawn with (the print's grid and which squares fit the plate: the art is made at it);
    `square` the one measured on the print (a ruler's 15.05 for 15.0 changes the scale, never the grid or the printed squares)."""
    n = 2 * int(np.ceil(PLATE_R / design))
    d = cv2.aruco.getPredefinedDictionary(DICT)
    if n * n // 2 > len(d.bytesList):
        raise ValueError(f"{design} mm squares need {n * n // 2} markers: the dictionary has {len(d.bytesList)} (use a larger square)")
    return Target(squares=(n, n), square=square, marker=MARKER_RATIO * square, dictionary=DICT, plate=design)


PLATE_TARGET = plate_target()


def texture(target: Target, ppm: float = TEXEL) -> np.ndarray:
    """The printed face as an 8-bit image at `ppm` px/mm, origin the board's corner (x right, y down): the board, blank where not printed.
    What vision/boardsynth.py `render(tex=...)` puts on the plate."""
    nx, ny = target.squares
    w, h = (target.size() * ppm).round().astype(int)
    img = target.board().generateImage((w, h), marginSize=0, borderBits=1)
    cx = np.minimum((np.arange(w) / (target.square * ppm)).astype(int), nx - 1)
    cy = np.minimum((np.arange(h) / (target.square * ppm)).astype(int), ny - 1)
    return np.where(printed(target.design())[np.ix_(cy, cx)], img, 255).astype(np.uint8)


def ink(target: Target) -> list[tuple[float, float, float, float]]:
    """The black rectangles (x, y, w, h; plate-frame mm, origin the plate's centre) of the printed squares and markers: the vector
    artwork, exact (the raster `texture` is the same drawing sampled; tests/test_vision_plate.py compares them)."""
    nx, ny = target.squares
    if target.marker is None:
        raise ValueError("plate: the target's marker is not set")
    s, m = target.square, float(target.marker)
    board = target.board()
    d = cv2.aruco.getPredefinedDictionary(target.dictionary)
    pr = printed(target.design())  # which squares are printed is the layout's (the design square); the geometry below is the measured print's
    probe = board.generateImage((nx * 16, ny * 16), marginSize=0, borderBits=1)  # 16 px a square: the squares' own colour at an inset point
    ids = iter(np.asarray(board.getIds()).ravel().tolist())
    half, out = target.size() / 2, []
    for j in range(ny):
        for i in range(nx):
            white = probe[j * 16 + 1, i * 16 + 1] > 128  # the square's own colour: marker squares are the white ones
            if white:
                mid = next(ids)  # ids run over the white squares in reading order
            if not pr[j, i]:
                continue
            x0, y0 = i * s - half[0], j * s - half[1]
            if not white:
                out.append((x0, y0, s, s))
                continue
            off = (s - m) / 2
            out += marker_ink(d, mid, x0 + off, y0 + off, m)
    return out


def marker_ink(d: cv2.aruco.Dictionary, mid: int, x: float, y: float, side: float) -> list[tuple[float, float, float, float]]:
    """The black rectangles (x, y, w, h; mm) of marker `mid` whose black square has its top-left corner at (x, y) and side `side`: a row's black run is one
    rectangle."""
    bits = d.markerSize + 2  # modules across a marker, border included
    mod = cv2.aruco.generateImageMarker(d, mid, bits)  # 1 px a module
    cell, out = side / bits, []
    for r in range(bits):
        c = 0
        while c < bits:
            if mod[r, c] == 0:
                c1 = c
                while c1 < bits and mod[r, c1] == 0:
                    c1 += 1
                out.append((x + c * cell, y + r * cell, (c1 - c) * cell, cell))
                c = c1
            else:
                c += 1
    return out


def outline_path() -> str:
    """SVG path of the plate's edge: the three flats joined by arcs of R (plate frame, y down: angles run clockwise on the page)."""
    phi = np.arccos(FLAT_D / PLATE_R)
    pts = []
    for a in np.radians(FLAT_ANGLES):
        pts.append((a - phi, a + phi))
    pt = lambda t: (PLATE_R * np.cos(t), PLATE_R * np.sin(t))
    d = [f"M {pt(pts[0][0])[0]:.4f} {pt(pts[0][0])[1]:.4f}"]
    for k, (_, t1) in enumerate(pts):
        d.append(f"L {pt(t1)[0]:.4f} {pt(t1)[1]:.4f}")  # along the flat
        nxt = pts[(k + 1) % 3][0] + (2 * np.pi if k == 2 else 0)
        d.append(f"A {PLATE_R} {PLATE_R} 0 0 1 {pt(nxt)[0]:.4f} {pt(nxt)[1]:.4f}")  # the arc to the next flat
    return " ".join(d) + " Z"


def svg(target: Target, check: bool = False) -> str:
    """The artwork as SVG in mm (viewBox on the plate's centre). `check` adds the outline, holes and the plate's axes: to look at, not to print."""
    rects = "".join(f'<rect x="{x:.4f}" y="{y:.4f}" width="{w:.4f}" height="{h:.4f}"/>' for x, y, w, h in ink(target))
    extra = ""
    if check:
        extra = (
            f'<g fill="none" stroke="#d33" stroke-width="0.15"><path d="{outline_path()}"/>'
            + "".join(f'<circle cx="{x:.4f}" cy="{y:.4f}" r="{HOLE_D / 2}"/>' for x, y in HOLES)
            + "</g>"
            '<g stroke="#08f" stroke-width="0.15"><path d="M -135 0 H 135 M 0 -135 V 135"/></g>'
        )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="270mm" height="270mm" viewBox="-135 -135 270 270">'
        f"<title>calibration plate, the face the camera sees: x right, y down, mm, origin the plate centre</title>"
        f"{'<rect x="-135" y="-135" width="270" height="270" fill="#fff"/>' if check else ''}"
        f'<g fill="#000" shape-rendering="crispEdges">{rects}</g>{extra}</svg>'
    )


def check_png(target: Target, ppm: float = 6.0) -> np.ndarray:
    """The artwork over the plate's outline and holes (red) and axes (blue), 270 mm square: to look at."""
    n = int(270 * ppm)
    img = np.full((n, n, 3), 255, np.uint8)
    tex = texture(target, ppm)
    h, w = tex.shape
    o = int(round((270 - target.size()[0]) / 2 * ppm))
    img[o : o + h, o : o + w] = tex[..., None]
    c, red = n // 2, (40, 40, 220)
    pix = lambda p: (int(round(c + p[0] * ppm)), int(round(c + p[1] * ppm)))
    normals = [np.array([np.cos(np.radians(a)), np.sin(np.radians(a))]) for a in FLAT_ANGLES]
    for t in np.linspace(0, 2 * np.pi, 4000):  # the arcs: the rim wherever no flat cuts it
        p = PLATE_R * np.array([np.cos(t), np.sin(t)])
        if all(p @ nm <= FLAT_D + 1e-6 for nm in normals):
            cv2.circle(img, pix(p), 1, red, -1)
    half = np.sqrt(PLATE_R**2 - FLAT_D**2)
    for nm in normals:
        tg = np.array([-nm[1], nm[0]])
        cv2.line(img, pix(nm * FLAT_D - tg * half), pix(nm * FLAT_D + tg * half), red, 2)
    for x, y in HOLES:
        cv2.circle(img, pix((x, y)), int(HOLE_D / 2 * ppm), red, 2)
    cv2.line(img, (0, c), (n, c), (255, 130, 0), 1)
    cv2.line(img, (c, 0), (c, n), (255, 130, 0), 1)
    cv2.putText(img, "face the camera sees: x right, y down, 270 mm", (10, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 1, cv2.LINE_AA)
    return img


def a3_pdf(target: Target, path: Path, printer_scale: float = 1.0) -> None:
    """The print sheet: A3 portrait, vector, 1 mm = 1 mm (print at "actual size"). The artwork, the plate's outline and holes as thin grey cut
    lines, centre ticks outside the plate, a 100 mm bar to measure the print with, and the facing and the axes.
    `printer_scale`: what the printer does to the page (a shop that prints at 97.5 % → 0.975): the whole sheet is drawn 1/printer_scale larger
    about the page's centre, so the print comes out at 1 mm = 1 mm (measure the bar anyway; the fits take the measured square)."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.collections import PatchCollection
    from matplotlib.patches import Circle, Rectangle

    W, H, cx, cy = 297.0, 420.0, 148.5, 185.0  # mm: the page, and the plate's centre on it
    fig = plt.figure(figsize=(W / 25.4, H / 25.4))
    ax = fig.add_axes((0, 0, 1, 1))
    k = 1.0 / printer_scale  # the page is shown through a smaller window: everything on it is k times bigger
    ax.set_xlim(W / 2 - W / 2 / k, W / 2 + W / 2 / k)
    ax.set_ylim(H / 2 + H / 2 / k, H / 2 - H / 2 / k)  # y down, as the artwork's frame
    ax.set_axis_off()
    ax.add_collection(
        PatchCollection([Rectangle((cx + x, cy + y), w, h) for x, y, w, h in ink(target)], facecolor="black", edgecolor="none", linewidth=0, antialiased=False)
    )
    grey = {"color": "#888888", "lw": 0.3}
    phi = np.degrees(np.arccos(FLAT_D / PLATE_R))
    pts = []
    for a in FLAT_ANGLES:  # the outline: each flat, then the arc to the next one
        pts += [(np.radians(a - phi), np.radians(a + phi))]
    for k, (_, t1) in enumerate(pts):
        t0n = pts[(k + 1) % 3][0] + (2 * np.pi if k == 2 else 0)
        flat = [(cx + PLATE_R * np.cos(t), cy + PLATE_R * np.sin(t)) for t in (pts[k][0], t1)]
        ax.plot(*zip(*flat, strict=True), **grey)
        arc = np.linspace(t1, t0n, 200)
        ax.plot(cx + PLATE_R * np.cos(arc), cy + PLATE_R * np.sin(arc), **grey)
    for x, y in HOLES:
        ax.add_patch(Circle((cx + x, cy + y), HOLE_D / 2, fill=False, edgecolor="#888888", linewidth=0.3))
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):  # centre ticks outside the plate: join opposite ones to find the centre
        ax.plot([cx + dx * 129, cx + dx * 136], [cy + dy * 129, cy + dy * 136], color="black", lw=0.5)
    ax.plot([cx - 50, cx + 50], [H - 30, H - 30], color="black", lw=0.8)
    for x in (cx - 50, cx + 50):
        ax.plot([x, x], [H - 33, H - 27], color="black", lw=0.8)
    ax.text(
        cx,
        H - 23,
        "PRINT AT 100 % / ACTUAL SIZE (no fit-to-page). Measure the bar: it must be 100.0 mm. Then set the board's square to 15 mm x (measured / 100).",
        ha="center",
        fontsize=6,
    )
    ax.text(
        cx,
        H - 16,
        "This is the face the CAMERA sees (the sheet's bottom face, against the moving plate). x to the right, y down, origin the plate's centre. Cut along the grey line.",
        ha="center",
        fontsize=6,
    )
    if printer_scale != 1.0:
        ax.text(
            cx,
            H - 9,
            f"Drawn {1 / printer_scale:.4f}x for a printer that prints at {printer_scale * 100:g} %: measure the bar, it must still read 100.0 mm.",
            ha="center",
            fontsize=6,
        )
    ax.text(
        cx,
        14,
        f"Calibration plate: ChArUco {target.squares[0]}x{target.squares[1]}, square {target.square:g} mm, marker {target.marker:.2f} mm, 4x4_250 (vision/plate.py)",
        ha="center",
        fontsize=8,
    )
    ax.annotate("", xy=(24, 36), xytext=(8, 36), arrowprops={"arrowstyle": "->", "lw": 0.6})
    ax.annotate("", xy=(8, 52), xytext=(8, 36), arrowprops={"arrowstyle": "->", "lw": 0.6})
    ax.text(26, 37, "+x", fontsize=6, va="center")
    ax.text(8, 56, "+y", fontsize=6, ha="center")
    fig.savefig(path, format="pdf")
    plt.close(fig)


STICKER_IDS = (
    168,
    171,
    177,
    188,
    245,
    248,
)  # DICT_4X4_250 ids ≥ 162 (the board's are 0–161): ≥ 3 bits from every board id (tests/test_vision_markers.py), 5 from each other
STICKER_SIDE = 12.0  # mm: the black square of a sticker's marker
MOVING_R = 140.0  # mm: the moving plate's radius (cad/plate_design.json `radius`): the stickers' plate, not the calibration sheet's
STICKER_R = (
    126.0  # mm: the centres' distance from the plate's centre: at the rim, outside the board (the user's choice, 2026-12-14; the bench in the docstring)
)
STICKER_ANGLES = (0.0, 24.0, 156.0, 180.0, 240.0, 300.0)  # deg (plate frame, x right, y down: clockwise on the page): clear of the mounts' shadows
BRACKETS = np.array(
    [[18.2, 116.1], [-18.2, 116.1], [-109.6, -42.3], [-91.4, -73.8], [91.4, -73.8], [109.6, -42.3]]
)  # the seats' three-hole groups' centres (rig `plate_holes`)
BRACKET_R = 25.0  # mm: a group's holes (≤ 15 mm out) and the bracket body beyond them (ASSUMED, check the CAD): no sticker closer than this plus its own reach


def sticker_target(side: float = STICKER_SIDE, r: float = STICKER_R, angles: tuple[float, ...] = STICKER_ANGLES) -> Markers:
    """The six stickers of the plate's underside: on a circle of `r` at `angles`, their markers aligned with the plate's axes (the sticker's own
    white square is `sticker_w` wide). Chosen by the bench in this module's docstring (the rim: the user's)."""
    a = np.radians(np.asarray(angles, float))
    return Markers(STICKER_IDS, tuple(zip(r * np.cos(a), r * np.sin(a), strict=True)), side)


STICKERS = sticker_target()


def sticker_w(m: Markers) -> float:
    """The sticker's white square, mm: the marker's black square and one module of white around it (the quiet zone a marker needs to be found)."""
    bits = cv2.aruco.getPredefinedDictionary(m.dictionary).markerSize + 2
    return m.side * (bits + 2) / bits


def sticker_ink(m: Markers) -> list[tuple[float, float, float, float]]:
    """The black rectangles (x, y, w, h; plate-frame mm) of the stickers' markers: the vector artwork."""
    d = cv2.aruco.getPredefinedDictionary(m.dictionary)
    return [r for mid, (cx, cy) in zip(m.ids, m.centers, strict=True) for r in marker_ink(d, mid, cx - m.side / 2, cy - m.side / 2, m.side)]


def sticker_texture(m: Markers, ppm: float = TEXEL, half: float = 140.0) -> np.ndarray:
    """The plate's underside as the camera sees it, the stickers on clear acrylic (grey 110): 8-bit at `ppm` px/mm, 2·half mm square, origin the
    corner (−half, −half) of the plate frame. What vision/boardsynth.py `render(tex=...)` puts on the plate (the bench of the stickers)."""
    n = int(round(2 * half * ppm))
    img = np.full((n, n), 110, np.uint8)
    w = sticker_w(m)
    for cx, cy in m.centers:
        x0, y0 = int(round((cx - w / 2 + half) * ppm)), int(round((cy - w / 2 + half) * ppm))
        img[y0 : y0 + int(round(w * ppm)), x0 : x0 + int(round(w * ppm))] = 255
    for x, y, rw, rh in sticker_ink(m):
        x0, y0 = int(round((x + half) * ppm)), int(round((y + half) * ppm))
        img[y0 : y0 + max(1, int(round(rh * ppm))), x0 : x0 + max(1, int(round(rw * ppm)))] = 0
    return img


def sticker_clear(m: Markers) -> bool:
    """Whether every sticker's white square lies on the moving plate (`MOVING_R`, `RIM` in from its edge) and clear of the brackets."""
    h, r = sticker_w(m) / 2, sticker_w(m) / np.sqrt(2)  # the white square's half side, its circumscribed radius
    c = np.asarray(m.centers, float)
    on = np.hypot(np.abs(c[:, 0]) + h, np.abs(c[:, 1]) + h) <= MOVING_R - RIM
    return bool(on.all() and (np.hypot(*(c[:, None, :] - BRACKETS[None]).transpose(2, 0, 1)) >= BRACKET_R + r).all())


def stickers_pdf(m: Markers, path: Path, printer_scale: float = 1.0) -> None:
    """The sticker sheet: 210 × 297 mm portrait (ISO paper), vector, 1 mm = 1 mm (print at "actual size", on sticker paper). Two columns of the six stickers, the second a
    spare of each (one lost or misplaced does not cost a second print: another print has another scale), thin grey cut lines round each white square,
    the id and the plate angle beside it (outside the square), a 100 mm bar to measure the print with. Each sticker is the artwork as the camera
    sees it (the camera looks at the print: no mirroring). `printer_scale` as `a3_pdf`'s."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.collections import PatchCollection
    from matplotlib.patches import Rectangle

    W, H, w = 210.0, 297.0, sticker_w(m)
    fig = plt.figure(figsize=(W / 25.4, H / 25.4))
    ax = fig.add_axes((0, 0, 1, 1))
    k = 1.0 / printer_scale
    ax.set_xlim(W / 2 - W / 2 / k, W / 2 + W / 2 / k)
    ax.set_ylim(H / 2 + H / 2 / k, H / 2 - H / 2 / k)
    ax.set_axis_off()
    d = cv2.aruco.getPredefinedDictionary(m.dictionary)
    rects = []
    for col in range(2):
        for i, (mid, (cx, cy)) in enumerate(zip(m.ids, m.centers, strict=True)):
            sx, sy = 30.0 + 90.0 * col, 50.0 + 33.0 * i  # each sticker's centre on the sheet
            rects += [Rectangle((sx + x - cx, sy + y - cy), rw, rh) for x, y, rw, rh in marker_ink(d, mid, cx - m.side / 2, cy - m.side / 2, m.side)]
            ax.add_patch(Rectangle((sx - w / 2, sy - w / 2), w, w, fill=False, edgecolor="#888888", linewidth=0.3))
            ang = np.degrees(np.arctan2(cy, cx)) % 360
            ax.text(sx + w / 2 + 3, sy, f"id {mid}{' (spare)' if col else ''}\nplate angle {ang:.0f}°, r {np.hypot(cx, cy):.0f} mm", fontsize=6, va="center")
    ax.add_collection(PatchCollection(rects, facecolor="black", edgecolor="none", linewidth=0, antialiased=False))
    ax.plot([W / 2 - 50, W / 2 + 50], [H - 30, H - 30], color="black", lw=0.8)
    for x in (W / 2 - 50, W / 2 + 50):
        ax.plot([x, x], [H - 33, H - 27], color="black", lw=0.8)
    ax.text(W / 2, H - 23, "PRINT AT 100 % / ACTUAL SIZE (no fit-to-page). Measure the bar: it must be 100.0 mm.", ha="center", fontsize=6)
    ax.text(W / 2, 20, f"Plate stickers: ArUco 4x4_250, marker {m.side:g} mm, sticker {w:.2f} mm square", ha="center", fontsize=8)
    ax.text(
        W / 2,
        28,
        "Cut along the grey line, keep the white margin. Stick under the moving plate (see the placement diagram), the printed face towards the camera.",
        ha="center",
        fontsize=6,
    )
    fig.savefig(path, format="pdf")
    plt.close(fig)


def stickers_check_png(m: Markers, ppm: float = 6.0) -> np.ndarray:
    """The placement diagram: the moving plate's edge (red), the calibration sheet's outline and holes on its top (grey: the stickers stay outside
    it), the seats' brackets (orange discs: no sticker there), and each sticker, its id and its angle; 290 mm square, x right, y down (the camera's
    view)."""
    n = int(290 * ppm)
    img = np.full((n, n, 3), 255, np.uint8)
    c, red, orange, grey = n // 2, (40, 40, 220), (0, 140, 255), (170, 170, 170)
    pix = lambda p: (int(round(c + p[0] * ppm)), int(round(c + p[1] * ppm)))
    cv2.circle(img, (c, c), int(round(MOVING_R * ppm)), red, 2)
    for t in np.linspace(0, 2 * np.pi, 4000):
        p = PLATE_R * np.array([np.cos(t), np.sin(t)])
        if all(p @ np.array([np.cos(np.radians(a)), np.sin(np.radians(a))]) <= FLAT_D + 1e-6 for a in FLAT_ANGLES):
            cv2.circle(img, pix(p), 1, grey, -1)
    half = np.sqrt(PLATE_R**2 - FLAT_D**2)
    for a in FLAT_ANGLES:
        nm = np.array([np.cos(np.radians(a)), np.sin(np.radians(a))])
        tg = np.array([-nm[1], nm[0]])
        cv2.line(img, pix(nm * FLAT_D - tg * half), pix(nm * FLAT_D + tg * half), grey, 1)
    for x, y in HOLES:
        cv2.circle(img, pix((x, y)), int(HOLE_D / 2 * ppm), grey, 1)
    for b in BRACKETS:
        cv2.circle(img, pix(b), int(BRACKET_R * ppm), orange, 1)
    cv2.line(img, (0, c), (n, c), (200, 200, 200), 1)
    cv2.line(img, (c, 0), (c, n), (200, 200, 200), 1)
    w = sticker_w(m)
    for mid, (cx, cy) in zip(m.ids, m.centers, strict=True):
        cv2.rectangle(img, pix((cx - w / 2, cy - w / 2)), pix((cx + w / 2, cy + w / 2)), (0, 0, 0), 1)
        for x, y, rw, rh in marker_ink(cv2.aruco.getPredefinedDictionary(m.dictionary), mid, cx - m.side / 2, cy - m.side / 2, m.side):
            cv2.rectangle(img, pix((x, y)), pix((x + rw, y + rh)), (0, 0, 0), -1)
        cv2.putText(
            img,
            f"{mid}  {np.degrees(np.arctan2(cy, cx)) % 360:.0f}deg",
            pix((cx - w / 2 - 6 if cx > 0 else cx - w / 2, cy + w / 2 + 6)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.45,
            (0, 0, 0),
            1,
            cv2.LINE_AA,
        )
    for k, line in enumerate(
        (
            "moving plate underside, the camera's view: x right, y down. red: plate edge R140; grey: calibration sheet; orange: no-sticker discs",
            "the sheet lies on the plate's TOP surface (drawn in this plane for reference only); the stickers go on the UNDERSIDE, in front of it",
        )
    ):
        cv2.putText(img, line, (8, 20 + 20 * k), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 0, 0), 1, cv2.LINE_AA)
    return img


def main() -> None:
    ap = argparse.ArgumentParser(description="Write the calibration plate's artwork (vision/plate.py).")
    ap.add_argument("-o", "--out", type=Path, default=paths.board_dir())
    ap.add_argument(
        "--printer-scale",
        type=float,
        default=1.0,
        help="what the printer does to the page (0.975: it prints at 97.5 %%); the sheet is drawn 1/this larger to cancel it",
    )
    a = ap.parse_args()
    t = plate_target()
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "plate_art.svg").write_text(svg(t))
    (a.out / "plate_check.svg").write_text(svg(t, check=True))
    cv2.imwrite(str(a.out / "plate_check.png"), check_png(t))
    a3_pdf(t, a.out / "plate_a3.pdf", a.printer_scale)
    stickers_pdf(STICKERS, a.out / "stickers_a4.pdf", a.printer_scale)
    cv2.imwrite(str(a.out / "stickers_placement.png"), stickers_check_png(STICKERS))
    v, p = valid(t), printed(t)
    print(
        f"{a.out}: {t.squares[0]}x{t.squares[1]} squares of {t.square} mm, marker {t.marker:.3f} mm; printed {int(p.sum())} squares, "
        f"{int(v.sum())} of {len(v.ravel())} corners valid; plate_a3.pdf is the A3 print sheet, plate_art.svg the bare artwork (the face the camera sees); "
        f"stickers_a4.pdf the {len(STICKERS.ids)} plate stickers (ids {STICKER_IDS}), stickers_placement.png where they go"
    )


if __name__ == "__main__":
    main()
