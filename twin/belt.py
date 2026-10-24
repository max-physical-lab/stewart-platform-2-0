"""GT2 open-belt geometry on the pitch circles (no OCCT: twin/gearbox.py's build and mech/gear.py's what-ifs share it)."""

from __future__ import annotations

import numpy as np


def open_belt(z1: int, z2: int, pitch: float, center: float) -> dict:
    """Open-belt geometry on the pitch circles: small-pulley wrap, teeth in
    mesh, belt pitch length."""
    r1, r2 = z1 * pitch / (2 * np.pi), z2 * pitch / (2 * np.pi)
    phi = np.arcsin((r2 - r1) / center)
    wrap = np.pi - 2 * phi
    length = 2 * center * np.cos(phi) + np.pi * (r1 + r2) + 2 * phi * (r2 - r1)
    return {"wrap_deg": float(np.degrees(wrap)), "teeth_in_mesh": float(z1 * wrap / (2 * np.pi)),
            "belt_len_mm": float(length), "belt_teeth": float(length / pitch)}
