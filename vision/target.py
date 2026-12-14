"""The calibration target: one large ChArUco board put on the plate for a calibration and taken off for play ("target mode").

The under-plate camera sees the plate's whole pose from the board (host/cal/boardfit.py, host/cal/boardhome.py). It is a mode, not a
fixture: printed opaque, it would hide the ball; printed on clear film its "white" cells would show whatever is above (light,
ceiling, the ball) and the markers' contrast would vary with it. What makes a removable board useful is that it goes back to
**the same place** every time (the plate's six holes stand over six seat heads: vision/plate.py): the camera's pose is fitted once
(boardfit), the board's placement on the plate with it, and a later re-home trusts both. Placed by eye (±2 mm, ±1°) only the
whole turns of a crank are sure (§ host/cal/boardhome.py).

The board in use is vision/plate.py's `PLATE_TARGET` (host/sense/marker.py `BOARD`). The defaults below are the older paper board (12×9,
19.5 mm, 5×5 bits): what a stored file without a target meant, and what the generic tests build; `plate` marks a board printed in part.

Two ways to put it on: `top` = lying on the plate's top, **printed face down**, seen through the 6 mm plate (the camera model,
hw/camera.py, refracts through it: up to ~1.7 mm of shift at the field's edge, so it is modeled, not ignored); `under` =
stuck below the plate, printed face down, seen through the cover only.

`Markers` is the other kind of target: a handful of single ArUco markers stuck permanently on the plate's underside (stickers), where the board
cannot stay (it hides the ball). Calibrated once against the board (host/cal/stickerfit.py `fit_markers`: each corner's place on the plate), they give
the plate's pose from the camera alone afterwards; the same `nominal`, `detector` and `detect` serve it, a corner is id 4·m + c.

Board coordinates are OpenCV's (x along the printed rows, y down the printed sheet, origin the board's corner); seen from the
camera (image x = world +X, image down = world +Y: rig JSON camera right/up) they map to the plate frame as x -> +X, y -> +Y,
centered: `nominal` is that placement, the fitted one is (x, y, yaw, scale) about it.
"""

from __future__ import annotations

import functools
from dataclasses import dataclass, replace
from typing import cast, overload

import cv2
import numpy as np

DICT = cv2.aruco.DICT_5X5_250  # 5×5 bits: robust at ~15 px a marker; 250 ids is far more than the board's 54
SURFACES = ("top", "under")
MARKER_RATIO = 0.75  # the marker side as a fraction of the square when a Target names none (vision/plate.py names its own, 0.65)


@dataclass(frozen=True)
class Target:
    squares: tuple[int, int] = (12, 9)  # along x, y: 234 × 176 mm, 88 inner corners, inside the field at the plate (±143 × ±108 mm)
    square: float = 19.5  # mm, as printed: measure the print (a 10-square span with calipers) and set it
    marker: float | None = None  # mm; None: MARKER_RATIO of the square (~65 px at the plate, 9 px a bit)
    surface: str = "top"
    dictionary: int = DICT
    plate: float | None = (
        None  # a board printed in part on the calibration plate (vision/plate.py): the square (mm) its layout was drawn with, which decides what is printed; `square` is the measured one
    )

    def __post_init__(self) -> None:
        object.__setattr__(self, "squares", tuple(self.squares))  # JSON gives a list: equal targets must compare equal
        if self.plate is False:  # the flag's first form was a bool (stored files: "plate": false = a whole board)
            object.__setattr__(self, "plate", None)
        if self.plate is True and self.marker is not None:  # the flag's first form (also stored): the layout was drawn at the square the print was made with
            object.__setattr__(self, "plate", float(self.square))
        if self.plate is not None and (self.plate is True or self.plate <= 0 or self.marker is None):
            raise ValueError(
                f"plate {self.plate!r}: the square (mm > 0) the layout was drawn with, and the marker's size with it (vision/plate.py plate_target)"
            )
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

    def design(self) -> Target:
        """The board as laid out: the square it was drawn with (`plate`), not the one measured on the print. A print scaled 0.3 % still prints the
        same squares: what is printed, and so which ids exist, is the layout's, never the ruler's."""
        if self.plate is None:
            return self
        marker = None if self.marker is None else self.marker * self.plate / self.square
        return replace(self, square=self.plate, marker=marker, plate=None)

    def usable(self) -> np.ndarray:
        """(n,) bool, by ChArUco id (read-only, cached): the corner exists on the print. Always, but on a plate board, where an edge
        corner with a square missing is detected 0.12-0.2 px off, 4× the others (tests/test_vision_plate.py). What `detect` keeps,
        what a simulated camera sees, what a pose plan counts."""
        return _usable(self)


@functools.cache
def _usable(target: Target) -> np.ndarray:
    if target.plate is not None:
        from .platemask import valid  # lazy: the plate's geometry (no import of this module back)

        out = valid(target.design()).ravel()
    else:
        out = np.ones(len(target.corners()), bool)
    out.flags.writeable = False
    return out


PAPER_BOARD = Target()  # the older paper board: what a stored file without a target meant (the store's oldest files, a skipwatch baseline without one)


def nominal(target: Printed, plate_top: float, plate_t: float) -> np.ndarray:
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


MARKER_DICT = cv2.aruco.DICT_4X4_250  # the stickers' dictionary: the plate's (vision/plate.py DICT), its ids 162–249 are the stickers' (the board uses 0–161)


@dataclass(frozen=True)
class Markers:
    """Single ArUco markers stuck on the plate (stickers), seen in the plate frame (x right, y down: the camera's view of the print, no mirroring).
    `centers` are the design (mm); where each corner was measured to be is the VisionBoard's map of the stickers (host/cal/stickerfit.py, stored
    as `stickers.map`: host/cal/geomstore.py `stickers`). Corner 4·m + c of marker m (`ids[m]`) is OpenCV's corner c: the
    marker's top-left, top-right, bottom-right, bottom-left as printed. `side`: the marker's black square, mm; the sticker is its white square around
    it (vision/plate.py)."""

    ids: tuple[int, ...]
    centers: tuple[tuple[float, float], ...]
    side: float
    surface: str = "under"
    dictionary: int = MARKER_DICT

    def __post_init__(self) -> None:
        object.__setattr__(self, "ids", tuple(int(i) for i in self.ids))
        object.__setattr__(self, "centers", tuple((float(x), float(y)) for x, y in self.centers))
        if len(self.ids) != len(self.centers) or len(set(self.ids)) != len(self.ids) or not self.ids:
            raise ValueError(f"markers: {len(self.ids)} ids and {len(self.centers)} centers (one of each per marker, the ids distinct)")
        if self.side <= 0 or self.surface not in SURFACES:
            raise ValueError(f"markers: side {self.side!r} mm > 0, surface {self.surface!r} one of {SURFACES}")

    def design_corners(self) -> np.ndarray:
        """(4n, 2) plate-frame mm of the corners as designed."""
        h = self.side / 2
        offs = np.array([[-h, -h], [h, -h], [h, h], [-h, h]])
        return np.concatenate([np.asarray(c, float) + offs for c in self.centers])

    def corners(self) -> np.ndarray:
        """(4n, 2) plate-frame mm: the design (the layout `nominal` places; a VisionBoard's map adds what was measured)."""
        return self.design_corners()

    def size(self) -> np.ndarray:
        return np.zeros(2)  # (the corners are already in the plate frame: `nominal` centres nothing)

    def usable(self) -> np.ndarray:
        return np.ones(4 * len(self.ids), bool)


Printed = Target | Markers  # what is printed on or under the plate: the ChArUco board, or single markers (the stickers)


def _params() -> cv2.aruco.DetectorParameters:
    params = cv2.aruco.DetectorParameters()
    params.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
    # one threshold window, at the markers' scale, a low constant: felix's camera at dusk (mean gray 27, 11-30) gave OpenCV's default
    # (windows 3, 13, 23; constant 7) 4.7 corners of 88 and this 60.4; in daylight 74.5 against 74.6, 56 against 19 ms a frame (felix
    # loaded); its corners within 0.024 px of the default's on average (max 0.14), frame-to-frame jitter 0.50 px against 0.48
    params.adaptiveThreshWinSizeMin = params.adaptiveThreshWinSizeMax = 33
    params.adaptiveThreshConstant = 2
    return params


def marker_dictionary(m: Markers) -> cv2.aruco.Dictionary:
    """The stickers' ids alone, as a dictionary: a code that is not one of them is no marker (the error correction is that of the few, the false
    positives that of none), and the dictionary index m is the marker's place in `m.ids`."""
    d = cv2.aruco.getPredefinedDictionary(m.dictionary)
    out = cv2.aruco.Dictionary(d.bytesList[list(m.ids)], d.markerSize, 1)
    return out


@overload
def detector(target: Target) -> cv2.aruco.CharucoDetector: ...
@overload
def detector(target: Markers) -> cv2.aruco.ArucoDetector: ...
def detector(target: Target | Markers) -> cv2.aruco.CharucoDetector | cv2.aruco.ArucoDetector:
    params = _params()
    if isinstance(target, Markers):
        # threshold windows 13, 23, 33 at OpenCV's constant 7, not the board's single window 33 at constant 2: a sticker is a lone ~50 px marker
        # whose white square is a few px wide against whatever the acrylic shows behind it, and against a bright surround the board's threshold
        # merges the marker's border with it (#1081). Board recording stick-1035, 78 stills: 4.76 stickers a still against 2.79, the corners
        # fitting at 1.22 px rms against 15.5; felix's 13 live frames 62 stickers against 31. Not OpenCV's own windows (3, 13, 23): as many on
        # the bench, but its 3 px window takes the white square's outer quad for the marker on renders (a 3.6 px corner at home).
        params.adaptiveThreshWinSizeMin, params.adaptiveThreshWinSizeMax, params.adaptiveThreshWinSizeStep = 13, 33, 10
        params.adaptiveThreshConstant = 7
        # a sticker's white square on clear acrylic makes a second, outer quad round the marker's own (the grey beside the white reads as dark to the
        # adaptive threshold): with OpenCV's 0.05 distance rule the bigger one wins the pair and fails to decode, and the marker is lost (bench: 5 to 8 %
        # of the visible ones, at any size). The stickers stand 60 mm apart: no two candidates are one marker's twins to merge.
        params.minMarkerDistanceRate = 0.0
        return cv2.aruco.ArucoDetector(marker_dictionary(target), params)
    cp = cv2.aruco.CharucoParameters()
    cp.minMarkers = 2  # a corner is kept only between two seen markers: a hand or a leg over the board costs only its corners
    return cv2.aruco.CharucoDetector(target.board(), cp, params)


def detect(target: Target | Markers, gray: np.ndarray, det: cv2.aruco.CharucoDetector | cv2.aruco.ArucoDetector | None = None) -> tuple[np.ndarray, np.ndarray]:
    """(ids (k,), pixels (k, 2), OpenCV's convention: pixel i centered at i) of the corners seen in a gray frame; k may be 0. Stickers: a marker seen
    gives its four corners, ids 4·m + c."""
    det = detector(target) if det is None else det
    if isinstance(target, Markers):
        seen, found, _ = cast(cv2.aruco.ArucoDetector, det).detectMarkers(gray)
        if found is None or len(found) == 0:
            return np.zeros(0, int), np.zeros((0, 2))
        quads = [np.asarray(q, float).reshape(4, 2) for q in seen]
        best: dict[
            int, int
        ] = {}  # a marker found twice (its border's outer and inner contour, at a scale the threshold window is small for): the larger quad is the border's edge
        for i, w in enumerate(found.ravel().astype(int).tolist()):
            if w not in best or cv2.contourArea(quads[i].astype(np.float32)) > cv2.contourArea(quads[best[w]].astype(np.float32)):
                best[w] = i
        order = sorted(best)  # (by the index in `m.ids` of each marker seen)
        return np.concatenate([4 * w + np.arange(4) for w in order]), np.concatenate([quads[best[w]] for w in order])
    corners, ids, _, _ = cast(cv2.aruco.CharucoDetector, det).detectBoard(gray)
    if ids is None or len(ids) == 0:
        return np.zeros(0, int), np.zeros((0, 2))
    ids, corners = ids.ravel().astype(int), corners.reshape(-1, 2).astype(float)
    keep = target.usable()[ids]
    return ids[keep], corners[keep]
