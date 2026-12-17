"""A synthetic view of the target board: what a camera of known K and distortion sees of the board at a known pose, rendered
by tracing every pixel's ray to the board plane (no refraction: the geometry tests of host/cal/boardfit.py run on pixels, through
the rig's refracting model; this is the detector's and the intrinsics' test bench).

`render(target, K, dist, R, t)`: R, t = the board frame in the camera's optical frame (x right, y down, z forward; mm), as
OpenCV's solvePnP gives it. Supersampled `ss`× and area-averaged, blurred (σ px), shot + read noise, 8 bit.
"""

from __future__ import annotations

import cv2
import numpy as np

from vision.target import Printed, Target

TEXEL = 8.0  # board texture px per mm


def texture(target: Target) -> np.ndarray:
    if target.plate is not None:  # printed in part: blank where no square is printed (vision/plate.py)
        from vision.plate import texture as printed  # lazy: plate imports target, never this module

        return printed(target, TEXEL)
    w, h = (target.size() * TEXEL).round().astype(int)
    return target.board().generateImage((w, h), marginSize=0, borderBits=1)


def corners_px(target: Target, K, dist, R, t) -> np.ndarray:
    """(n, 2) OpenCV pixels of every ChArUco corner (the truth a detection is compared to)."""
    pts = np.column_stack([target.corners(), np.zeros(len(target.corners()))])
    px, _ = cv2.projectPoints(pts, cv2.Rodrigues(np.asarray(R, float))[0], np.asarray(t, float), K, dist)
    return px.reshape(-1, 2)


def render(
    target: Printed,
    K,
    dist,
    R,
    t,
    size=(1280, 960),
    ss: int = 2,
    blur: float = 0.7,
    noise: float = 2.0,
    background: int = 110,
    seed: int = 0,
    tex: np.ndarray | None = None,
    texel: float = TEXEL,
) -> np.ndarray:
    w, h = size
    u, v = np.meshgrid((np.arange(w * ss) + 0.5) / ss - 0.5, (np.arange(h * ss) + 0.5) / ss - 0.5)
    pts = np.column_stack([u.ravel(), v.ravel()]).reshape(-1, 1, 2)
    n = cv2.undistortPoints(pts, np.asarray(K, float), np.asarray(dist, float)).reshape(-1, 2)
    d = np.column_stack([n, np.ones(len(n))])  # ray directions, camera frame
    R, t = np.asarray(R, float), np.asarray(t, float)
    db, ob = d @ R, -R.T @ t  # in the board frame: origin ob, direction db
    lam = -ob[2] / db[:, 2]
    xb = ob[:2] + lam[:, None] * db[:, :2]  # board mm where the ray meets the plane z = 0
    xb[lam <= 0] = -1e6
    if tex is None:
        if not isinstance(target, Target):
            raise ValueError(
                "render: single markers have no board texture: pass `tex` (vision/stickers.py sticker_texture)"
            )
        tex = texture(
            target
        )  # `tex`: the printed face at `texel` px/mm (vision/plate.py `texture`: a board printed in part)
    mx = (xb[:, 0] * texel - 0.5).reshape(h * ss, w * ss).astype(np.float32)
    my = (xb[:, 1] * texel - 0.5).reshape(h * ss, w * ss).astype(np.float32)
    img = cv2.remap(tex, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=background)
    img = cv2.resize(img.astype(np.float32), (w, h), interpolation=cv2.INTER_AREA)
    if blur > 0:
        img = cv2.GaussianBlur(img, (0, 0), blur)
    rng = np.random.default_rng(seed)
    img = img + rng.normal(0, 1, img.shape) * np.sqrt(noise**2 + 0.02 * img)
    return np.clip(img.round(), 0, 255).astype(np.uint8)
