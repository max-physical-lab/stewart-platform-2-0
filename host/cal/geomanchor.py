"""The camera's anchor: the world-fixed camera re-fitted to the mechanism as the store has it, before the bundle adjustment.

The camera's 6 and the six zeros both move the plate as a near-rigid body at a pose; only how the zeros' move changes with the pose
(J) tells them apart, ~1 mm over the box (12-01). So which of the two carries a frame offset is decided by the start and the priors,
not by the data: a camera fitted with another mechanism (skipwatch's baseline, rods 0.5-9.3 mm off CAD) put model B's zeros 8.6 mm
off the machine a ruler measured (docs/geometric-identification.md §8). The homing owns the zeros; the camera follows them: re-fitted
here on the pose differences (the camera's plate pose less the encoders' FK), it starts the fit in the homing's frame and is the
camera's prior there.
"""

from __future__ import annotations

import numpy as np

W = np.array([1.0, 1.0, 1.0, 4.0, 4.0, 4.0])  # a pose difference's weights (mm; deg as ~4 mm: the camera's ~240 mm lever)
STEP = 0.5  # the finite difference on the camera's entries (mm, deg)
ITERS = 3  # Gauss-Newton steps (12-01: the first lands within 1e-3 of the last)


def difference(vb, p: dict, ik, s) -> tuple[np.ndarray, np.ndarray] | None:
    """(pose, difference): the camera's plate pose of still `s` (mm, deg) and that pose less the encoders' FK through `ik`; None: the
    camera does not place it, the IK does not reach it, or the FK does not converge from it."""
    try:
        pose, _ = vb.estimate(s.obs["board"], p)
        if not ik.reach(pose)[1].all():
            return None
        return pose, pose - ik.forward(s.q, guess=pose, chord=False)
    except ValueError:  # (NotPlaceable is one; the FK's no-convergence another)
        return None


def differences(vb, p: dict, ik, stills: list) -> tuple[np.ndarray, np.ndarray]:
    """(poses, differences) (n, 6) each, of every still `difference` gives."""
    got = [g for s in stills if (g := difference(vb, p, ik, s)) is not None]
    return np.array([g[0] for g in got]), np.array([g[1] for g in got])


def refit(vb, p0: dict, ik, stills: list, iters: int = ITERS) -> tuple[np.ndarray, list[float]]:
    """The camera (6) whose plate poses best match the encoders' FK (Gauss-Newton on the weighted differences of `stills`), and the rms
    weighted difference before each step and after the last."""
    cam, hist = np.asarray(p0["camera"], float).copy(), []
    start = [(s, g[1]) for s in stills if (g := difference(vb, p0, ik, s)) is not None]

    def r(c) -> np.ndarray:  # (a still the camera stops placing at c keeps its start's row: the same rows at every c)
        p = {**p0, "camera": c}
        return np.concatenate([(g[1] if (g := difference(vb, p, ik, s)) is not None else d) * W for s, d in start])

    for _ in range(iters):
        r0 = r(cam)
        hist.append(round(float(np.sqrt(np.mean(r0 ** 2))), 4))
        J = np.column_stack([(r(cam + STEP * np.eye(6)[k]) - r0) / STEP for k in range(6)])
        cam = cam - np.linalg.lstsq(J, r0, rcond=None)[0]
    hist.append(round(float(np.sqrt(np.mean(r(cam) ** 2))), 4))
    return cam, hist
