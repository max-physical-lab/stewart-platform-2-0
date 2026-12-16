"""The calibration plate's outline, holes and which squares of its board are printed: geometry only (vision/plate.py has the pattern and the
artwork; vision/target.py `detect` asks `valid` here, so this module imports no Target at run time)."""

from __future__ import annotations

from typing import Protocol

import numpy as np


class Board(Protocol):
    """What the mask reads of a vision/target.py Target (a structural type: importing Target here would be a cycle)."""

    @property
    def squares(self) -> tuple[int, int]: ...

    @property
    def square(self) -> float: ...

    def size(self) -> np.ndarray: ...


PLATE_R = 125.0  # mm (cad/calibration_plate.step)
FLAT_D = 111.176611891  # mm: each flat's distance from the centre (chord 114.276)
FLAT_ANGLES = (
    90.0,
    210.0,
    330.0,
)  # deg: the flats' normals in the plate frame (x right, y down): the three motor pairs
HOLE_D = 6.0  # mm: the six holes over the innermost M3 head of each seat
HOLES = np.array(
    [
        [-10.539, 103.177],
        [10.539, 103.177],
        [-84.084, -60.715],
        [-94.623, -42.462],
        [94.623, -42.462],
        [84.084, -60.715],
    ]
)
# (the STEP's circles; tests/test_vision_plate.py checks them against it and against the rig's `legs[i].plate_holes`: a seat's innermost M3 head)
RIM = 1.0  # mm of blank sheet inside the edge (a laser cut's and a print's registration)
HOLE_KEEP = HOLE_D / 2 + 1.5  # mm: no ink closer than this to a hole's centre (a head stands in it)


def inside(p: np.ndarray, keep: float = RIM) -> np.ndarray:
    """(n,) bool: points inside the plate's outline, `keep` mm from its edge and `HOLE_KEEP` from every hole."""
    p = np.atleast_2d(np.asarray(p, float))
    ok = np.hypot(p[:, 0], p[:, 1]) <= PLATE_R - keep
    for a in FLAT_ANGLES:
        n = np.array([np.cos(np.radians(a)), np.sin(np.radians(a))])
        ok &= p @ n <= FLAT_D - keep
    for h in HOLES:
        ok &= np.hypot(*(p - h).T) >= HOLE_KEEP
    return ok


def printed(target: Board) -> np.ndarray:
    """(ny, nx) bool: the squares printed: all four corners inside the plate."""
    nx, ny = target.squares
    i, j = np.meshgrid(np.arange(nx + 1), np.arange(ny + 1))
    xy = np.column_stack([i.ravel(), j.ravel()]) * target.square - target.size() / 2
    ok = inside(xy).reshape(ny + 1, nx + 1)
    whole = ok[:-1, :-1] & ok[1:, :-1] & ok[:-1, 1:] & ok[1:, 1:]
    x0, y0 = (
        i[:-1, :-1] * target.square - target.size()[0] / 2,
        j[:-1, :-1] * target.square - target.size()[1] / 2,
    )  # each square's top-left corner
    for (
        hx,
        hy,
    ) in (
        HOLES
    ):  # a hole can sit inside a square with all four corners clear of it: no ink within HOLE_KEEP of a hole's centre
        dx = np.maximum.reduce([x0 - hx, np.zeros_like(x0), hx - (x0 + target.square)])
        dy = np.maximum.reduce([y0 - hy, np.zeros_like(y0), hy - (y0 + target.square)])
        whole &= np.hypot(dx, dy) >= HOLE_KEEP
    return whole


def valid(target: Board) -> np.ndarray:
    """(N,) bool, by ChArUco id: the corner's four squares are all printed (a saddle the detector can place)."""
    p = printed(target)
    return p[:-1, :-1] & p[1:, :-1] & p[:-1, 1:] & p[1:, 1:]  # (ny-1, nx-1), row-major = the ids' order
