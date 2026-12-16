"""The full model: the main STEP plus accessory STEPs.

An accessory is exported from the same Shapr3D design into its own file
(e.g. the camera, added after the main export). It must carry at least one
reference body that also exists in the main CAD (same body name, volume and
bounding box): proof that it was exported in the main frame, so its solids
are used as they are. References are dropped, and so are specks (vendor
models carry zero-thickness lettering far below the mesh tolerance); the
rest join the model under the accessory's id namespace.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from .step_parts import Part, load_parts

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_STEP = ROOT / "cad" / "simplified.step"
ACCESSORIES = {"cam": ROOT / "cad" / "camera.step"}  # id namespace -> file
FRAME_TOL_MM = 0.01  # reference bbox agreement
TWIN_VOL_TOL = 1e-4  # relative: an accessory body and its main-CAD twin (same name); they differ by far more
SPECK_MM3 = 0.01  # smallest real solid in the model is ~15 mm^3


def _bbox(p: Part) -> np.ndarray:
    b = p.solid.bounding_box()
    return np.array([b.min.X, b.min.Y, b.min.Z, b.max.X, b.max.Y, b.max.Z])


def register(acc: list[Part], main: list[Part], what: str) -> list[Part]:
    """Accessory solids minus references and specks; fails unless every
    reference sits exactly where its main-CAD twin does."""
    acc = [p for p in acc if p.solid.volume >= SPECK_MM3]
    twins = {}
    for p in acc:
        same = [
            m
            for m in main
            if p.body and m.body == p.body and abs(m.solid.volume - p.solid.volume) <= TWIN_VOL_TOL * m.solid.volume
        ]
        if same:
            off = min(np.abs(_bbox(m) - _bbox(p)).max() for m in same)
            if off > FRAME_TOL_MM:
                raise ValueError(
                    f"{what}: reference '{p.body}' is {off:.3f} mm off its main-CAD twin; re-export it in the main frame"
                )
            twins[p.id] = p
    if not twins:
        raise ValueError(
            f"{what}: no reference body shared with the main CAD; export it together with a main body to fix its frame"
        )
    return [p for p in acc if p.id not in twins]


def load_model(step: Path = DEFAULT_STEP) -> list[Part]:
    parts = load_parts(step)
    main = list(parts)
    for ns, path in ACCESSORIES.items():
        parts += register(load_parts(path, ns), main, path.name)
    return parts
