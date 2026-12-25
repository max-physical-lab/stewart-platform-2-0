"""Synthetic frames of the under-plate camera: the sim's own camera model (hw/camera.py) drawn as an image.

The ball is a sphere of known radius at a known 3-D point, ray-traced through the same pinhole and the same two acrylic
slabs the filters assume (`Camera.ray_of`, `_shift`), so what the detector is judged against, `Camera.project` and
`Camera.diameter`, is the model's, and any difference is the detector's or the model's "outline center = projected
center" simplification (hw/camera.py), not a drawing shortcut. Around it, what the real image will have and the
detector must survive: the plate's printed markers are drawn ON TOP of the ball (the plate is between the lens and
the ball, the ink is opaque), a bright glare blob (the lens' reflection in the cover), a lamp-lit ceiling gradient with texture, the
lens' PSF, motion blur over the exposure, the camera's own sharpening, shot and read noise, 8-bit quantisation. Pixel convention: pixel i covers
[i, i+1) in the model's (u, v) (its center is i + 0.5; the optical center is (w/2, h/2)).

Two lightings (`Imaging.polarity`): "bright" the ball lit from the camera's side against a dim ceiling (Lambert light
from the lens, plus ambient), "dark" the ball in silhouette against a lit ceiling. Which one the real rig shows is
decided on its first image (`python -m vision.snap`), not here.
"""

from __future__ import annotations

import functools
from dataclasses import dataclass

import cv2
import numpy as np

from hw.camera import Camera

from . import markers


@dataclass(frozen=True)
class Imaging:
    exposure: float = 0.002  # s (ASSUMED); brightness is relative to 2 ms
    blur_px: float = 0.7  # Gaussian PSF sigma, px
    read_noise: float = 2.0  # gray levels rms (of 255)
    shot_gain: float = 0.5  # shot noise variance = gain × gray level
    polarity: str = "bright"  # "bright" | "dark" (module doc)
    ball_albedo: float = 0.85
    ambient: float = 0.35  # the fraction of the ball's brightness that does not depend on its tilt to the lens
    markers: bool = True
    glare: bool = True
    seed: int = 0  # the ceiling's texture
    sharpen: float = 0.0  # the camera's own sharpening (`_sharpened`), 1.05 as measured on REAL; 0: none


SHARPEN_RING = np.abs(np.hypot(*np.mgrid[-3:4, -3:4]) - 3.0) < 0.45  # the pixels about 3 px away


def _sharpened(img: np.ndarray, amount: float) -> np.ndarray:
    """What the camera makes of its picture: each pixel moved away from the mean of those about 3 px off, a dark one much more than a bright one.
    Fitted to the tennis ball's edge in 60 full-size REAL pictures (2026-12-25): for 2 px outside the ball it is darker than the background by
    0.24 of the step, 3.5 px out no more, inside brighter by 0.05; the way back is an edge of 0.15-0.26 of the ball's own (here 0.17-0.20)."""
    detail = img - cv2.filter2D(img, -1, (SHARPEN_RING / SHARPEN_RING.sum()).astype(np.float32))
    return img + amount * np.where(detail < 0, detail, 0.15 * detail)


@functools.cache
def _ceiling(w: int, h: int, seed: int, level: float) -> np.ndarray:
    rng = np.random.default_rng(seed)
    low = cv2.resize(rng.normal(0, 1, (6, 8)).astype(np.float32), (w, h), interpolation=cv2.INTER_CUBIC)
    v, u = np.mgrid[0:h, 0:w].astype(np.float32)
    return level * (1 + 0.25 * (u / w - 0.5) - 0.15 * (v / h - 0.5) + 0.12 * low)


def _sphere(
    cam: Camera, R: np.ndarray, c: np.ndarray, r: float, img: np.ndarray, dark: bool, im: Imaging, ss: int = 3
) -> None:
    """Composite one sphere (center c, radius r, mm) into img (float 0..1) by `ss`² rays a pixel."""
    px = cam.project(c, R)
    half = float(cam.diameter(c, R, r, px)) / 2 * 1.3 + 4
    x0, x1 = int(max(0, px[0] - half)), int(min(cam.w, px[0] + half + 1))
    y0, y1 = int(max(0, px[1] - half)), int(min(cam.h, px[1] + half + 1))
    if x1 <= x0 or y1 <= y0:
        return
    o = (np.arange(ss) + 0.5) / ss
    u = (np.arange(x0, x1)[None, :, None, None] + o[None, None, None, :]) + np.zeros((y1 - y0, 1, ss, 1))
    v = (np.arange(y0, y1)[:, None, None, None] + o[None, None, :, None]) + np.zeros((1, x1 - x0, 1, ss))
    a, b = (u - cam.cx) / cam.f, (v - cam.cy) / cam.f
    d = cam.dir + a[..., None] * cam.right - b[..., None] * cam.up  # (h, w, ss, ss, 3), not yet unit
    d = d / np.linalg.norm(d, axis=-1, keepdims=True)
    o3 = cam.eye + cam._shift(cam.ray_of(px), R)  # where the ray past the slabs starts (the ball's own: a constant)
    q = o3 - c
    bq = d @ q
    disc = bq**2 - (q @ q - r * r)
    hit = disc >= 0
    t = -bq - np.sqrt(np.where(hit, disc, 0))
    n = (q + t[..., None] * d) / r
    cos = np.clip(-(n * d).sum(-1), 0, 1)
    shade = (0.12 + 0.3 * cos) if dark else im.ball_albedo * (im.ambient + (1 - im.ambient) * cos)
    cov = hit.mean((2, 3))
    col = np.where(hit, shade, 0).sum((2, 3)) / np.maximum(hit.sum((2, 3)), 1)
    box = img[y0:y1, x0:x1]
    img[y0:y1, x0:x1] = box * (1 - cov) + col * cov


def _markers(cam: Camera, R: np.ndarray, x_mm: np.ndarray, img: np.ndarray, level: float) -> None:
    """Dark (or, on a dark-lit scene, black) printed dots over everything else."""
    for p in markers.points(cam):
        w = x_mm + R @ p
        u = cam.project(w, R)
        rad = float(cam.f * markers.MARK_R / np.linalg.norm(w - cam.eye))
        x0, x1 = int(u[0] - rad - 2), int(u[0] + rad + 3)
        y0, y1 = int(u[1] - rad - 2), int(u[1] + rad + 3)
        if x1 <= 0 or y1 <= 0 or x0 >= cam.w or y0 >= cam.h:
            continue
        x0, y0, x1, y1 = max(x0, 0), max(y0, 0), min(x1, cam.w), min(y1, cam.h)
        xs, ys = np.arange(x0, x1) + 0.5 - u[0], np.arange(y0, y1)[:, None] + 0.5 - u[1]
        cov = np.clip(rad - np.hypot(xs, ys) + 0.5, 0, 1)
        box = img[y0:y1, x0:x1]
        img[y0:y1, x0:x1] = box * (1 - cov) + level * cov


def render(
    cam: Camera,
    R: np.ndarray,
    x_mm: np.ndarray,
    centers,
    radius: float,
    im: Imaging = Imaging(),
    rng: np.random.Generator | None = None,
    velocity: np.ndarray | None = None,
) -> np.ndarray:
    """An 8-bit gray frame (h, w) of a ball of `radius` mm at `centers` (world mm, a point or a list of points) with
    the plate at rotation R and origin x_mm (world mm; the plate frame of hw/camera.py). `velocity` (mm/s, world):
    the ball moves over the exposure (its centre at mid-exposure is `centers`). rng None: noiseless."""
    dark = im.polarity == "dark"
    img = _ceiling(cam.w, cam.h, im.seed, 0.8 if dark else 0.2).copy() * min(im.exposure / 0.002, 1.6)
    if im.glare and not dark:
        v, u = np.mgrid[0 : cam.h, 0 : cam.w].astype(np.float32)
        img += 0.18 * np.exp(-((u - 880) ** 2 + (v - 250) ** 2) / (2 * 38.0**2)) * min(im.exposure / 0.002, 1.6)
    cs = np.atleast_2d(np.asarray(centers, float))
    for c in cs:
        if velocity is None or not np.any(velocity):
            _sphere(cam, R, c, radius, img, dark, im)
            continue
        ends = (
            cam.project(c - np.asarray(velocity, float) * im.exposure / 2, R),
            cam.project(c + np.asarray(velocity, float) * im.exposure / 2, R),
        )
        steps = int(np.clip(np.ceil(np.hypot(*(ends[1] - ends[0]))), 5, 41))  # (sub-exposure positions, averaged: about
        # one a pixel of travel, so the smear is a smear and not a row of ghosts)
        acc = np.zeros_like(img)
        for k in range(steps):
            s = (k / (steps - 1) - 0.5) * im.exposure
            a = img.copy()
            _sphere(cam, R, c + s * np.asarray(velocity, float), radius, a, dark, im)
            acc += a
        img = acc / steps
    if im.markers:
        _markers(cam, R, np.asarray(x_mm, float), img, 0.03)
    if im.blur_px > 0:
        img = cv2.GaussianBlur(img, (0, 0), im.blur_px)
    if im.sharpen > 0:
        img = _sharpened(img, im.sharpen)
    g = np.clip(img, 0, 1.0) * 255
    if rng is not None:
        g = g + rng.normal(0, 1, g.shape) * np.sqrt(im.read_noise**2 + im.shot_gain * g)
    return np.clip(np.rint(g), 0, 255).astype(np.uint8)


def level_plate(cam: Camera) -> tuple[np.ndarray, np.ndarray]:
    """(R, x_mm) of the plate level at home: the camera model's frame."""
    return np.eye(3), cam.center + np.array([0.0, 0.0, 0.0])


def truth(cam: Camera, R: np.ndarray, c: np.ndarray, radius: float) -> tuple[np.ndarray, float]:
    """(pixel, apparent diameter px) the model gives the ball: what a frame is judged by."""
    px = cam.project(c, R)
    return px, float(cam.diameter(c, R, radius, px))
