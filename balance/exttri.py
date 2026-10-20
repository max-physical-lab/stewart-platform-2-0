"""Triangulation of the external cameras' pixels (pinhole cameras only; balance/extcam.py re-exports `triangulate`)."""

from __future__ import annotations

import numpy as np


def triangulate(cams, uv, sigma_px) -> tuple[np.ndarray, np.ndarray]:
    """The ball's center (mm) and its 3×3 covariance from ≥ 2 simultaneous pixels uv (m, 2) in cameras `cams`
    (m world ExtCam: `ExtRig.at`): DLT, one Gauss–Newton step on the pixels; sigma_px: scalar or (m,)."""
    uv = np.asarray(uv, float)
    sig = np.broadcast_to(np.asarray(sigma_px, float), (len(cams),))
    rows = []
    for cam, p in zip(cams, uv):
        s, M = cam.spec, cam.matrix()
        xn, yn = (p[0] - s.w / 2) / s.f, (p[1] - s.h / 2) / s.f
        rows += [xn * M[2] - M[0], yn * M[2] - M[1]]
    X = np.linalg.svd(np.array(rows))[2][-1]
    X = X[:3] / X[3]
    W = np.repeat(1 / sig ** 2, 2)

    def lin(X):
        J, r = [], []
        for cam, p in zip(cams, uv):
            c = cam.rot @ (X - cam.pos)
            Jp = cam.spec.f * np.array([[1 / c[2], 0, -c[0] / c[2] ** 2], [0, 1 / c[2], -c[1] / c[2] ** 2]]) @ cam.rot
            J.append(Jp)
            r.append(p - cam.project(X)[0])
        return np.vstack(J), np.concatenate(r)

    J, r = lin(X)
    X = X + np.linalg.solve(J.T @ (W[:, None] * J), J.T @ (W * r))  # one step: the DLT is within a pixel or two
    J, _ = lin(X)
    return X, np.linalg.inv(J.T @ (W[:, None] * J))
