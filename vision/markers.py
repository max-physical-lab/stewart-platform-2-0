"""The plate's printed markers as the camera sees them: what the detector must not take for the ball.

The layout is **[open]** (the user prints it, docs/bringup.md §1.1/§2: five dots at least, host/sense/marker.py's MARKS);
this is the synthetic scene's: a 40 mm grid of 3 mm-radius dots on the plate's top surface. The ink is opaque and lies
between the lens and a ball above the plate, so a dot can cut the ball's disc and its limb. `decoys` is what
`Detector.detect(decoys=…)` takes: where each dot shows now and how big, for the plate where the host believes it is.
"""

from __future__ import annotations

import numpy as np

from hw.camera import Camera

MARK_STEP = 40.0  # mm between the printed markers (a grid; host/sense/marker.py's five are a subset)
MARK_R = 3.0  # mm: marker radius
MARK_EDGE = 128.0  # mm: the grid stops here (the plate is 140)


def points(cam: Camera) -> np.ndarray:
    """(k, 3) plate-frame mm of the markers on the plate's top surface."""
    g = np.arange(-3, 4) * MARK_STEP
    xy = np.array([[a, b] for a in g for b in g if np.hypot(a, b) <= MARK_EDGE])
    return np.column_stack([xy, np.full(len(xy), cam.plate_top)])


def decoys(cam: Camera, R: np.ndarray, x_mm: np.ndarray) -> np.ndarray:
    """(k, 3): u, v, diameter (px) of each marker in the image, plate rotation R and origin x_mm (world mm)."""
    out = []
    for p in points(cam):
        w = np.asarray(x_mm, float) + R @ p
        u = cam.project(w, R)
        if cam.in_image(u):
            out.append([u[0], u[1], 2 * cam.f * MARK_R / np.linalg.norm(w - cam.eye)])
    return np.array(out).reshape(-1, 3)
