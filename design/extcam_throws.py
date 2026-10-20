"""The throws the external-camera studies average over, as design/extcam_sim.py Paths.

- drops: Catch's grid, a ball let go at rest `h` m above the plate top, `r` mm off the axis (the trial's cases);
- incoming: Return's INCOMING rows (returning/reach.py: the pitcher's throws from D m out, H m up, flight time T);
- side: throws from the side (catching/observe.py `throws`): from (−D, 0) at elevation α, H above the plate, aimed at its center.
The plate waits at pose z `Z_CATCH` (Catch: catching/machine.py wait_z) or `Z_RETURN` (Return's sheets, returning/reach.py setup);
`plate(z)` is its world rotation, origin and top-face height there.
"""

from __future__ import annotations

import json

import numpy as np

from balance.ball import BALLS
from balance.extvis import PLATE_TOP
from balance.plant import ASSETS
from catching.observe import throws as side_throws
from returning.reach import INCOMING, incoming

from .extcam_sim import Path

Z_CATCH, Z_RETURN = 85.0, 30.0  # mm pose z of the plate while it waits (host/catch.py wait_z, returning/reach.py z_b)
DROPS = [(h, r) for h in (0.3, 0.5, 1.0, 2.0, 4.0) for r in (0.0, 60.0, 120.0)]
SIDE = [(D, a, H) for D in (1.0, 2.0) for a in (20.0, 45.0) for H in (0.3, 1.0)]


def center() -> np.ndarray:
    return np.array(json.loads((ASSETS / "rig.json").read_text())["platform"]["center"], float)


def plate(z: float) -> tuple[np.ndarray, np.ndarray, float]:
    """(R, origin mm, top face height) of the level plate at pose z."""
    x = center() + [0.0, 0.0, z]
    return np.eye(3), x, float(x[2] + PLATE_TOP)


def drops(ball: str = "golf", grid=DROPS) -> list[tuple[Path, tuple]]:
    b, (R, x, top) = BALLS[ball], plate(Z_CATCH)
    return [(Path.of([r, 0.0, top + b.radius * 1e3 + h * 1e3], [0, 0, 0], top, b, f"drop {h:g} m r{r:g}"), (R, x, top)) for h, r in grid]


def returns(ball: str = "golf") -> list[tuple[Path, tuple]]:
    b, (R, x, top) = BALLS[ball], plate(Z_RETURN)
    out = []
    for label, D, H, T in INCOMING:
        from balance.camera import Camera  # noqa: PLC0415

        cam = Camera(json.loads((ASSETS / "rig.json").read_text()))
        t, p, v = incoming(cam, Z_RETURN, b, D, H, T)
        out.append((Path.of(p[0], v[0], top, b, label), (R, x, top)))
    return out


def sides(ball: str = "golf", grid=SIDE) -> list[tuple[Path, tuple]]:
    b, (R, x, top) = BALLS[ball], plate(Z_CATCH)
    out = []
    for D, a, H in grid:
        th = side_throws(D, a, H, top * 1e-3, b)
        out.append((Path.of(th["p0"][0] * 1e3 + [x[0], x[1], 0], th["v0"][0] * 1e3, top, b, f"side {D:g} m {a:g}° {H:g} m"), (R, x, top)))
    return out
