"""PlateGap: a manual reference, the gap between the base's top plate and the moving plate measured with a ruler at a held pose
(docs/geometric-identification.md §8: 157 mm at home, 12-01). It sees one number of the plate's pose, the height of the plate's
underside over the top plate's upper face; it has no parameters of its own. In the identification core (host/cal/geomsolve.py) it
pins what the camera cannot tell from the zeros: their common mode in z.

    gap(pose) = z of (the plate's underside below its centre, carried by the pose) - the top plate's upper face

Both faces are CAD's (catalog JSON bboxes of `platform/moving_plate` and `frame/top_plate`), carried to pose 0 by rig JSON
`platform.zero_placement`; the centre and the pose convention are the IK's (kin/crank.py: centre + pose[:3], rotation about it)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from core.rig import zero_placement_of
from kin.crank import pose_rotation

from . import NotPlaceable

PLATE, TOP = (
    "platform/moving_plate",
    "frame/top_plate",
)  # catalog names: the moving plate (its underside), the base's top plate (its face)


@dataclass(frozen=True)
class GapObs:
    gap_mm: float  # the ruler's reading
    sd_mm: float = 1.0  # its sigma (a steel rule read by eye across a gap, at the plate's edge)

    @property
    def sd(self) -> float:
        return self.sd_mm


class PlateGap:
    name = "ruler"
    robust = False  # a reference, not one of many noisy observations: the core fits it quadratically (host/cal/geomsolve.py loss)

    def __init__(self, rig: dict, catalog: dict, center: np.ndarray):
        """rig: rig JSON; catalog: catalog JSON; center: the IK's plate centre at pose 0 (CrankIK.center)."""
        box = {e["name"]: e["bbox"] for e in catalog["parts"] if e["name"] in (PLATE, TOP)}
        if set(box) != {PLATE, TOP}:
            raise ValueError(f"PlateGap: the catalog lacks {sorted({PLATE, TOP} - set(box))}")
        self.top = float(box[TOP][1][2])  # the top plate's upper face (mm, base frame)
        self.center = np.asarray(center, float)
        under = float(box[PLATE][0][2]) + float(zero_placement_of(rig)["t"][2])  # the underside's z at pose 0
        self.arm = np.array(
            [0.0, 0.0, under - self.center[2]]
        )  # centre -> the underside below it, in the plate's frame

    @classmethod
    def of_assets(cls, assets: Path, center: np.ndarray) -> PlateGap:
        return cls(
            json.loads((assets / "rig.json").read_text()), json.loads((assets / "catalog.json").read_text()), center
        )

    # ---- the blocks: none ----
    def sizes(self) -> dict[str, int]:
        return {}

    def sd(self, block: str) -> np.ndarray:
        raise KeyError(f"PlateGap has no block {block!r}")

    def zeros(self) -> dict[str, np.ndarray]:
        return {}

    def touch(self, block: str, obs: GapObs) -> np.ndarray:
        raise KeyError(f"PlateGap has no block {block!r}")

    # ---- the model ----
    def predict(self, pose, p: dict | None = None) -> float:
        pose = np.asarray(pose, float)
        under = self.center + pose[:3] + pose_rotation(*pose[3:6]) @ self.arm
        return float(under[2] - self.top)

    def residual(self, pose, p: dict, obs: GapObs) -> np.ndarray:
        return np.array([(self.predict(pose) - obs.gap_mm) / obs.sd_mm])

    def estimate(self, obs: GapObs, p: dict, guess=None) -> tuple[np.ndarray, np.ndarray]:
        """Not a pose: a gap is one number (the core places the still by the encoders)."""
        raise NotPlaceable("a ruler's gap fixes the plate's height, not its pose")
