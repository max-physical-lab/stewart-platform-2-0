"""The calibration target: one large ChArUco board put on the plate for a calibration and taken off for play ("target mode").

The under-plate camera sees the plate's whole pose from the board (host/cal/boardfit.py, host/cal/boardhome.py). It is a mode, not a
fixture: printed opaque, it would hide the ball; printed on clear film its "white" cells would show whatever is above (light,
ceiling, the ball) and the markers' contrast would vary with it. What makes a removable board useful is that it goes back to
**the same place** every time (vision/backing.py: a disc over the seats' 18 M3 heads): the camera's pose is fitted once
(boardfit), the board's placement on the plate with it, and a later re-home trusts both. Placed by eye (±2 mm, ±1°) only the
whole turns of a crank are sure (§ host/cal/boardhome.py).

Two ways to put it on: `top` = lying on the plate's top, **printed face down**, seen through the 6 mm plate (the camera model,
hw/camera.py, refracts through it: up to ~1.7 mm of shift at the field's edge, so it is modeled, not ignored); `under` =
stuck below the plate, printed face down, seen through the cover only.

Board coordinates are OpenCV's (x along the printed rows, y down the printed sheet, origin the board's corner); seen from the
camera (image x = world +X, image down = world +Y: rig JSON camera right/up) they map to the plate frame as x -> +X, y -> +Y,
centered: `nominal` is that placement, the fitted one is (x, y, yaw, scale) about it.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

DICT = cv2.aruco.DICT_5X5_250  # 5×5 bits: robust at ~15 px a marker; 250 ids is far more than the board's 54
SURFACES = ("top", "under")
MARKER_RATIO = 0.75  # the marker side as a fraction of the square: the one definition


@dataclass(frozen=True)
class Target:
    squares: tuple[int, int] = (12, 9)  # along x, y: 234 × 176 mm, 88 inner corners, inside the field at the plate (±143 × ±108 mm)
    square: float = 19.5  # mm, as printed: measure the print (a 10-square span with calipers) and set it
    marker: float | None = None  # mm; None: MARKER_RATIO of the square (~65 px at the plate, 9 px a bit)
    surface: str = "top"
    dictionary: int = DICT
    plate: bool = False  # printed in part, on the calibration plate (vision/plate.py): `detect` drops the corners whose four squares are not all printed

    def __post_init__(self) -> None:
        object.__setattr__(self, "squares", tuple(self.squares))  # JSON gives a list: equal targets must compare equal
        if self.marker is None:
            object.__setattr__(self, "marker", MARKER_RATIO * self.square)
        if self.surface not in SURFACES:
            raise ValueError(f"surface {self.surface!r}: one of {SURFACES}")

    def board(self) -> cv2.aruco.CharucoBoard:
        d = cv2.aruco.getPredefinedDictionary(self.dictionary)
        marker = self.marker if self.marker is not None else MARKER_RATIO * self.square
        return cv2.aruco.CharucoBoard(self.squares, self.square, marker, d)

    def corners(self) -> np.ndarray:
        """(n, 2) board-frame mm of every inner corner, row i = ChArUco id i."""
        return np.asarray(self.board().getChessboardCorners(), float)[:, :2]

    def size(self) -> np.ndarray:
        return np.array(self.squares, float) * self.square


def nominal(target: Target, plate_top: float, plate_t: float) -> np.ndarray:
    """(n, 3) plate-frame mm of the corners at the nominal placement: centered, board x along +X, on the surface the target
    lies on (`plate_top`: the plate's top above its frame's origin, `plate_t` its thickness: plant/camera.Camera)."""
    xy = target.corners() - target.size() / 2
    z = plate_top if target.surface == "top" else plate_top - plate_t
    return np.column_stack([xy, np.full(len(xy), z)])


def placed(base: np.ndarray, place) -> np.ndarray:
    """`base` (n, 3; nominal) moved in the plate's plane by place = (x mm, y mm, yaw deg, scale − 1): scaled about the
    board's center, turned, shifted. The board lies flat on the plate, so its height and tilt are not free."""
    x, y, yaw, s = np.asarray(place, float)
    c, sn = np.cos(np.radians(yaw)), np.sin(np.radians(yaw))
    xy = (1 + s) * base[:, :2] @ np.array([[c, sn], [-sn, c]]) + [x, y]
    return np.column_stack([xy, base[:, 2]])


def detector(target: Target) -> cv2.aruco.CharucoDetector:
    params = cv2.aruco.DetectorParameters()
    params.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
    # one threshold window, at the markers' scale, a low constant: felix's camera at dusk (mean gray 27, 11-30) gave OpenCV's default
    # (windows 3, 13, 23; constant 7) 4.7 corners of 88 and this 60.4; in daylight 74.5 against 74.6, 56 against 19 ms a frame (felix
    # loaded); its corners within 0.024 px of the default's on average (max 0.14), frame-to-frame jitter 0.50 px against 0.48
    params.adaptiveThreshWinSizeMin = params.adaptiveThreshWinSizeMax = 33
    params.adaptiveThreshConstant = 2
    cp = cv2.aruco.CharucoParameters()
    cp.minMarkers = 2  # a corner is kept only between two seen markers: a hand or a leg over the board costs only its corners
    return cv2.aruco.CharucoDetector(target.board(), cp, params)


def detect(target: Target, gray: np.ndarray, det: cv2.aruco.CharucoDetector | None = None) -> tuple[np.ndarray, np.ndarray]:
    """(ids (k,), pixels (k, 2), OpenCV's convention: pixel i centered at i) of the corners seen in a gray frame; k may be 0."""
    det = detector(target) if det is None else det
    corners, ids, _, _ = det.detectBoard(gray)
    if ids is None or len(ids) == 0:
        return np.zeros(0, int), np.zeros((0, 2))
    ids, corners = ids.ravel().astype(int), corners.reshape(-1, 2).astype(float)
    if target.plate:  # a corner at the plate's rim with a square missing is placed 0.12-0.2 px off, 4× the others (tests/test_vision_plate.py)
        from .platemask import valid  # lazy: the plate's geometry (no import of this module back)

        keep = valid(target).ravel()[ids]
        ids, corners = ids[keep], corners[keep]
    return ids, corners


def sheet(target: Target, dpi: int = 300, margin_mm: float = 10.0, cuts=()) -> np.ndarray:
    """The printable image (gray, white margin) at `dpi`: print at 100 % (no fit-to-page), then measure `square`.
    The print is the camera's view: lay it face down with its top edge (image row 0) toward −Y. `cuts`: circles [x, y, r]
    (plate frame mm, the nominal placement) drawn as thin gray lines to cut along (vision/backing.py)."""
    ppm = dpi / 25.4
    w, h = (target.size() * ppm).round().astype(int)
    m = int(round(margin_mm * ppm))
    img = target.board().generateImage((w, h), marginSize=0, borderBits=1)
    out = np.full((h + 2 * m, w + 2 * m), 255, np.uint8)
    out[m : m + h, m : m + w] = img
    half = target.size() / 2
    for x, y, r in cuts:  # sub-pixel centers (shift 4): the hole is where the screw head is, to 0.01 mm
        c = np.round(((np.array([x, y]) + half) * ppm + m - 0.5) * 16).astype(int)
        cv2.circle(out, (int(c[0]), int(c[1])), int(round(r * ppm * 16)), 128, max(1, int(ppm / 5)), cv2.LINE_AA, 4)
    cv2.putText(
        out,
        f"face down, this edge -Y | square {target.square} mm | {target.squares[0]}x{target.squares[1]}",
        (m, int(m * 0.7)),
        cv2.FONT_HERSHEY_SIMPLEX,
        ppm * 0.12,
        0,
        max(1, int(ppm / 8)),
        cv2.LINE_AA,
    )  # ~3 mm tall
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="Write the printable calibration target (vision/target.py).")
    ap.add_argument("out", type=Path, help="PNG path")
    ap.add_argument("--dpi", type=int, default=300)
    ap.add_argument("--square", type=float, default=Target.square)
    a = ap.parse_args()
    t = Target(square=a.square)
    cv2.imwrite(str(a.out), sheet(t, a.dpi), [cv2.IMWRITE_PNG_COMPRESSION, 9])
    w, h = t.size()
    print(f"{a.out}: {w:.0f} x {h:.0f} mm board at {a.dpi} dpi; print at 100 %, measure a 10-square span, pass --square to the fit")


if __name__ == "__main__":
    main()
