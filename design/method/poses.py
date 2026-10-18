"""The pose sets of a design's evaluation (design/fullmodel.mjs taskPoses,
reachPoses): home + every ray at s = 0.5 and 1, of the task box (task) or of
what the design reaches along it (reach: min(s_ray, 1))."""

from __future__ import annotations

HALF = [25, 25, 25, 15, 15, 20]  # the task box's half-widths (mm, deg)
HOME = [0, 0, 0, 0, 0, 0]


def task_poses(dirs, half=HALF) -> list:
    return [HOME] + [[v * s * half[k] for k, v in enumerate(d)] for d in dirs for s in (0.5, 1)]


def reach_poses(rays, half=HALF) -> list:
    return [HOME] + [[v * s * min(r["s"], 1) * half[k] for k, v in enumerate(r["dir"])] for r in rays for s in (0.5, 1)]
