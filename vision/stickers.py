"""The plate-underside stickers: six single ArUco markers on the moving plate, found when the calibration board is not whole in the frame.

    uv run python -m vision.stickers [-o DIR] [--printer-scale 0.975]
        stickers_a4.pdf / stickers_placement.png   the six stickers (`STICKERS`) at 1:1 and where they go

**The stickers** (the plate tilted past the board's view; `Markers` in vision/target.py): six single ArUco markers on the moving plate's
underside, found when the board is not whole in the frame, their corners fitted once with the board on (host/cal/stickerfit.py). Chosen by a
synthetic bench (the rig's pinhole camera through the 6 mm acrylic, render → detect → the fitted corners → the plate's pose (host/sense/board.py VisionBoard) → legs; PSF σ 0.7 px, noise 2;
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

from .plate import TEXEL, marker_ink
from .platemask import FLAT_ANGLES, FLAT_D, HOLE_D, HOLES, PLATE_R, RIM
from .target import Markers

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
    ap = argparse.ArgumentParser(description="Write the plate stickers' sheet and placement diagram (vision/stickers.py).")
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
    cv2.imwrite(str(a.out / "stickers_placement.png"), stickers_check_png(STICKERS))
    print(f"{a.out}: stickers_a4.pdf the {len(STICKERS.ids)} plate stickers (ids {STICKER_IDS}), stickers_placement.png where they go")


if __name__ == "__main__":
    main()
