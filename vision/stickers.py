"""The plate-underside stickers: single ArUco markers on the moving plate, found when the calibration board is not whole in the frame.

    uv run python -m vision.stickers [-o DIR] [--printer-scale 0.975]
        stickers_a4.pdf   the stickers (`STICKERS`) at 1:1, a spare of each, a 100 mm bar to measure the print with

**What is known up front** is what is printed: the dictionary, the ids and the side (`Markers` in vision/target.py). Where each sticker went is not:
it is measured once with the board on (host/cal/stickerfit.py: every corner's place on the plate, stored as `stickers.map`), and until then the
stickers place nothing (host/cal/geomstore.py `stickers` refuses). There is no layout: hand-stuck stickers land anywhere, turned any way (the
bench's six: 3–10 mm off a drawn layout and turned 3°…180°), so a layout would be a second, wrong source for that one fact (the user, 2026-12-14).

**Where to stick them** (one rule): anywhere on the underside the camera sees, not over the checker grid (a sticker hides the board corners behind it,
and the one fit needs the board), each sticker's centre at least `MIN_GAP` (20 mm) from every other's. MIN_GAP is the detector's: two stickers
rendered side by side and diagonally through the rig's camera (PSF 0.7 px, noise 2; home and 29 poses up to +40 mm, ±10° of tilt, ±20° of yaw):
at 16 mm between centres (the white squares touching) one of the pair is lost in 60 of 120 views, at 17 mm in 8, from 18 mm none, the corners as
good as a lone sticker's (p95 0.50 px against 0.52); 2 mm on top for the hand.

**The size** (synthetic bench: the rig's pinhole camera through the 6 mm acrylic, render → detect → fitted corners → the plate's pose (host/sense/board.py
VisionBoard) → legs; PSF σ 0.7 px, noise 2; 50 poses per slip set and 50 in the operating envelope, six stickers at the rim):
  * 12 mm marker (16 mm sticker). Corner error p50/p95 0.28/0.47 px at 12 mm, 0.49/1.38 at 6 mm; at σ 1.6 px, noise 8 the 12 mm marker loses 0–3 of ~200
    visible, 8 mm 6–17 %. The bench's detector had windows of 13–33 px and `minMarkerDistanceRate` 0 (the white square on clear acrylic makes twin quads; the default dropped 5–8 % there; with
    the detector of vision/target.py now, 37 of 360 sticker views lost against 39, the same).
  * end to end at the rim (render → detect → fit → pose → legs, 50 poses a set): fewer than 2 markers in 4–12 %, pose error p95 0.33–0.87 mm /
    0.16–0.41° (max 1.53 mm / 0.72°), crank error p95 0.67–1.52°; the whole turn classified right in every pose read from ≥ 2 markers.
  * the margin that matters is not noise but a systematic vision-vs-FK frame offset: the worst leg's crank moves 1.2/2.6/8 deg per mm of pose offset
    (p50/p95/max) and 2.2/4.7/9.3 deg per degree of tilt or yaw, so 4.3 mm (p95) or 1.4 mm (worst) of unmodelled offset eats the 11.25°.
  * a ball over a sticker (home pose, 0–32 mm off its centre, pingpong/golf/tennis): found in 54/54, error p95 0.28 px against 0.29 clean.
  The real camera is not this bench's: its stickers' paper reads gray 60–100 beside a light ring at 185 (12-21; the render's is white on 110), of which the first detector read two of the seven whole ones;
  vision/target.py `detector` has the real frames' numbers. Unmeasured: the stickers' print scale and the adhesive's thickness (the fit reads the scale: 0.985 on the bench's print).
"""

from __future__ import annotations

import argparse
from pathlib import Path

import cv2
import numpy as np

from core import paths

from .plate import TEXEL, marker_ink
from .target import Markers

STICKER_IDS = (
    168,
    171,
    177,
    188,
    245,
    248,
    165,
    181,
    208,
    225,
)  # DICT_4X4_250 ids ≥ 162 (the board's are 0–161): ≥ 3 bits from every board id (tests/test_vision_markers.py), 4 from each other
STICKER_SIDE = 12.0  # mm: the black square of a sticker's marker
STICKERS = Markers(STICKER_IDS, STICKER_SIDE)
MIN_GAP = 20.0  # mm: the least distance between two stickers' centres (the bench in this module's docstring: 18 clean, 2 for the hand)


def sticker_w(m: Markers) -> float:
    """The sticker's white square, mm: the marker's black square and one module of white around it (the quiet zone a marker needs to be found)."""
    bits = cv2.aruco.getPredefinedDictionary(m.dictionary).markerSize + 2
    return m.side * (bits + 2) / bits


def squares(m: Markers, centers) -> np.ndarray:
    """(4n, 2) plate-frame mm: the corners, in print order, of `m`'s markers stuck square to the plate's axes at `centers` (n, 2). A render's or a
    test's world, never the stickers' truth (that is the fitted map)."""
    h = m.side / 2
    offs = np.array([[-h, -h], [h, -h], [h, h], [-h, h]])
    return np.concatenate([np.asarray(c, float) + offs for c in np.asarray(centers, float)])


def sticker_ink(m: Markers, centers) -> list[tuple[float, float, float, float]]:
    """The black rectangles (x, y, w, h; plate-frame mm) of `m`'s markers at `centers`, square to the axes: the vector artwork of a render."""
    d = cv2.aruco.getPredefinedDictionary(m.dictionary)
    return [
        r
        for mid, (cx, cy) in zip(m.ids, np.asarray(centers, float), strict=True)
        for r in marker_ink(d, mid, cx - m.side / 2, cy - m.side / 2, m.side)
    ]


def sticker_texture(m: Markers, centers, ppm: float = TEXEL, half: float = 140.0) -> np.ndarray:
    """The plate's underside as the camera sees it, `m`'s stickers at `centers` on clear acrylic (grey 110): 8-bit at `ppm` px/mm, 2·half mm square,
    origin the corner (−half, −half) of the plate frame. What tests/boardsynth.py `render(tex=...)` puts on the plate (the stickers' benches)."""
    n = int(round(2 * half * ppm))
    img = np.full((n, n), 110, np.uint8)
    w = sticker_w(m)
    for cx, cy in np.asarray(centers, float):
        x0, y0 = int(round((cx - w / 2 + half) * ppm)), int(round((cy - w / 2 + half) * ppm))
        img[y0 : y0 + int(round(w * ppm)), x0 : x0 + int(round(w * ppm))] = 255
    for x, y, rw, rh in sticker_ink(m, centers):
        x0, y0 = int(round((x + half) * ppm)), int(round((y + half) * ppm))
        img[y0 : y0 + max(1, int(round(rh * ppm))), x0 : x0 + max(1, int(round(rw * ppm)))] = 0
    return img


def stickers_pdf(m: Markers, path: Path, printer_scale: float = 1.0) -> None:
    """The sticker sheet: 210 × 297 mm portrait (ISO paper), vector, 1 mm = 1 mm (print at "actual size", on sticker paper). Two columns of the stickers, the second a
    spare of each (one lost or misplaced does not cost a second print: another print has another scale), thin grey cut lines round each white square,
    the id beside it (outside the square), a 100 mm bar to measure the print with. Each sticker is the artwork as the camera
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
        for i, mid in enumerate(m.ids):
            sx, sy = 30.0 + 90.0 * col, 50.0 + 21.0 * i  # each sticker's centre on the sheet
            rects += [
                Rectangle((x, y), rw, rh)
                for x, y, rw, rh in marker_ink(d, mid, sx - m.side / 2, sy - m.side / 2, m.side)
            ]
            ax.add_patch(Rectangle((sx - w / 2, sy - w / 2), w, w, fill=False, edgecolor="#888888", linewidth=0.3))
            ax.text(sx + w / 2 + 3, sy, f"id {mid}{' (spare)' if col else ''}", fontsize=6, va="center")
    ax.add_collection(PatchCollection(rects, facecolor="black", edgecolor="none", linewidth=0, antialiased=False))
    ax.plot([W / 2 - 50, W / 2 + 50], [H - 30, H - 30], color="black", lw=0.8)
    for x in (W / 2 - 50, W / 2 + 50):
        ax.plot([x, x], [H - 33, H - 27], color="black", lw=0.8)
    ax.text(
        W / 2,
        H - 23,
        "PRINT AT 100 % / ACTUAL SIZE (no fit-to-page). Measure the bar: it must be 100.0 mm.",
        ha="center",
        fontsize=6,
    )
    ax.text(
        W / 2,
        20,
        f"Plate stickers: ArUco 4x4_250, marker {m.side:g} mm, sticker {w:.2f} mm square",
        ha="center",
        fontsize=8,
    )
    ax.text(
        W / 2,
        28,
        f"Cut along the grey line, keep the white margin. Stick under the moving plate, printed face to the camera: anywhere it sees, off the checker grid, centres {MIN_GAP:g} mm or more apart.",
        ha="center",
        fontsize=6,
    )
    fig.savefig(path, format="pdf")
    plt.close(fig)


def main() -> None:
    ap = argparse.ArgumentParser(description="Write the plate stickers' sheet (vision/stickers.py).")
    ap.add_argument("-o", "--out", type=Path, default=paths.board_dir())
    ap.add_argument(
        "--printer-scale",
        type=float,
        default=1.0,
        help="what the printer does to the page (0.975: it prints at 97.5 %%); the sheet is drawn 1/this larger to cancel it",
    )
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    stickers_pdf(STICKERS, a.out / "stickers_a4.pdf", a.printer_scale)
    print(
        f"{a.out}: stickers_a4.pdf the {len(STICKERS.ids)} plate stickers (ids {STICKER_IDS}); stick them anywhere the camera sees (vision/stickers.py)"
    )


if __name__ == "__main__":
    main()
