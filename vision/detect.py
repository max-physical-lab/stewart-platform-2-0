"""Find the ball in a gray frame: a pixel, an apparent diameter and how far to trust them.

Two steps. **Acquire** (no prior): top-hat (bright ball) or black-hat (dark ball) at half resolution with a kernel just
over the largest ball, thresholded against the frame's own robust noise level, connected components kept if they are
ball sized and round; each is a seed. **Refine** (a seed, or the last frame's ball moved to now: **track**, which skips
the acquisition and is the common case): the outline is sampled along `rays` rays from the seed (`cv2.warpPolar`, float,
half-pixel steps), each ray's edge is the steepest falling (bright ball) or rising (dark) step near the seed radius,
located to a sub-pixel by a parabola; the edge points go to a robust ellipse fit (vision/ellipse.py: a printed marker
over the limb, the glare, a stray edge fall out as outliers) and the sphere's own center is read off the ellipse's cone
(it is not the ellipse's center), so `px` is `Camera.project`'s and `d_px` (the outline's minor axis) `Camera.diameter`'s.
An edge fit rather than a centroid: it does not shrink with the Lambert limb darkening, nor care that a marker cuts a hole
in the disc, and blur widens the edge symmetrically. Confidence = inlier fraction × edge strength against the derivative's
own noise × ellipse residual; the glare's soft blob and a marker's dot score low where a ball scores 0.8–1.

Coordinates in and out: the model's (pixel i covers [i, i+1), vision/synth.py), converted from OpenCV's (center at i)
here and nowhere else.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from . import ellipse


@dataclass(frozen=True)
class DetectorSpec:
    polarity: str = "bright"  # ball brighter than what is behind it ("bright"), darker ("dark"), or "either" (both searched)
    d_min: float = 8.0  # px: apparent diameter limits of what is looked for
    d_max: float = 260.0
    scale: int = 2  # acquisition runs on the frame decimated by this
    k_sigma: float = 6.0  # acquisition threshold, robust sigmas of the top-hat above its median
    min_contrast: float = 20.0  # gray levels: the faintest ball (inside against outside) that is looked for
    rays: int = 64
    min_conf: float = 0.5  # below it a frame has no ball (px None)
    max_seeds: int = 6
    track_margin: float = 0.35  # a tracked ball's apparent diameter may differ from the prior's by this fraction
    edge_sigma: float = 0.6  # px: smoothing along each ray before its edge is taken (on top of the lens' own blur)
    edge_bias: float = 0.0  # px, outward per edge: added to the fitted outline (what a bench measurement of a ball of known size gives)


HOUGH_D = 96.0  # px: a spec whose smallest ball is at least this acquires by Hough circles. The hat filters need a background that is
# flat across a kernel wider than the ball; a tennis ball near the lens (300 px) against a ceiling panel and a wall gave no seed at all
# (REAL 2026-12-12), Hough on the frame decimated to d_min ≈ 16 px found it in 0.6 ms.


@dataclass(frozen=True)
class Detection:
    px: np.ndarray  # (2,) the sphere's center, model pixels (what Camera.project returns)
    d_px: float  # outline's minor axis, px (Camera.diameter)
    conf: float  # 0..1
    center: np.ndarray  # (2,) the outline ellipse's own center, model pixels (differs from px off the axis)
    axes: tuple[float, float]  # fitted outline's (major, minor) full axes, px
    inliers: int
    rays: int  # how many rays had an edge inside the image
    snr: float  # median edge step against the derivative's noise
    rms: float  # inliers' distance from the ellipse, px
    mode: str  # "track" | "acquire"
    polarity: str
    angle: float = 0.0  # deg: the major axis's direction in the image (OpenCV: x right, y down)


def _odd(n: float) -> int:
    n = int(n)
    return n + 1 - n % 2


def _median_counts(cnt: np.ndarray) -> float:
    """np.median of the values a histogram counts (bin i holds value i): exact, the two middle values averaged."""
    n = int(cnt.sum())
    cum = np.cumsum(cnt)
    lo = int(np.searchsorted(cum, (n - 1) // 2, side="right"))
    return float(lo) if n % 2 else (lo + int(np.searchsorted(cum, n // 2, side="right"))) / 2.0


def _decoy(det: Detection, decoys: np.ndarray | None) -> bool:
    if decoys is None or len(decoys) == 0:
        return False
    near = np.hypot(*(decoys[:, :2] - det.px).T) < 0.5 * decoys[:, 2]
    return bool(np.any(near & (np.abs(decoys[:, 2] - det.d_px) < 0.3 * decoys[:, 2])))


class Detector:
    def __init__(self, spec: DetectorSpec = DetectorSpec(), f: float | None = None, principal: tuple[float, float] | None = None):
        """f, principal (px): the lens (hw/camera.py): without them `px` is the ellipse's center."""
        self.spec, self.f, self.c0 = spec, f, principal

    def detect(self, gray: np.ndarray, prior: tuple[float, float, float] | None = None, decoys: np.ndarray | None = None) -> Detection | None:
        """The ball in gray (uint8, h × w); `prior` (u, v, d px: the ball where it should be now) tracks instead of searching.
        `decoys` (k × 3: u, v, d px): things known not to be the ball (the plate's printed markers where the host believes
        the plate is): a candidate centered on one (within half its diameter) and of its size (within 30 %) is dropped,
        which a dark ball against a lit ceiling needs (a marker is as round and as dark as it)."""
        pols = ("bright", "dark") if self.spec.polarity == "either" else (self.spec.polarity,)
        if prior is not None:
            for pol in pols:
                det = self._refine(gray, prior[0] - 0.5, prior[1] - 0.5, prior[2], pol, "track", self.spec.track_margin)
                if det is not None and det.conf >= self.spec.min_conf and not _decoy(det, decoys):
                    return det
        best: Detection | None = None
        for pol in pols:
            for cx, cy, d in self._seeds(gray, pol, decoys):
                det = self._refine(gray, cx, cy, d, pol, "acquire", 0.5)
                if det is not None and det.conf >= self.spec.min_conf and not _decoy(det, decoys) and (best is None or det.conf > best.conf):
                    best = det
        return best

    def _seeds(self, gray: np.ndarray, pol: str, decoys: np.ndarray | None = None) -> list[tuple[float, float, float]]:
        """(x, y, d) in OpenCV pixels of round ball-sized blobs, roundest and biggest first."""
        if self.spec.d_min >= HOUGH_D:
            return self._circles(gray)
        s, sp = self.spec.scale, self.spec
        small = cv2.resize(gray, None, fx=1 / s, fy=1 / s, interpolation=cv2.INTER_AREA) if s > 1 else gray
        k = cv2.getStructuringElement(cv2.MORPH_RECT, (_odd(sp.d_max * 1.1 / s),) * 2)
        th8 = np.asarray(cv2.morphologyEx(small, cv2.MORPH_TOPHAT if pol == "bright" else cv2.MORPH_BLACKHAT, k), dtype=np.uint8)  # 0..255
        med = _median_counts(np.bincount(th8.ravel(), minlength=256))  # == np.median of the float32 values, exact
        dev2 = np.abs(2 * th8.astype(np.int16) - round(2 * med)).astype(np.int16, copy=False)  # 2·|th − med|: an integer, median exact too
        sig = 1.4826 * (_median_counts(np.bincount(dev2.ravel())) / 2.0)
        th = th8.astype(np.float32)
        mask = (th > max(med + sp.k_sigma * max(sig, 0.5), 0.5 * sp.min_contrast)).astype(np.uint8)
        for u, v, dd in decoys if decoys is not None else ():  # known non-balls cut out first: a marker touching a ball must not join it
            cv2.circle(mask, (int((u - 0.5) / s), int((v - 0.5) / s)), int(0.55 * dd / s) + 1, 0, -1)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        n, _, st, cen = cv2.connectedComponentsWithStats(mask, connectivity=8)
        out = []
        for i in range(1, n):
            w, h, area = st[i, cv2.CC_STAT_WIDTH], st[i, cv2.CC_STAT_HEIGHT], st[i, cv2.CC_STAT_AREA]
            d = 2 * np.sqrt(area / np.pi) * s
            fill, aspect = area / (w * h), max(w, h) / max(min(w, h), 1)
            if not (0.6 * sp.d_min <= d <= 1.2 * sp.d_max) or aspect > 2.2 or fill < 0.4:
                continue
            out.append((fill * area, (cen[i, 0] + 0.5) * s - 0.5, (cen[i, 1] + 0.5) * s - 0.5, max(d, sp.d_min)))
        out.sort(reverse=True)
        return [(x, y, d) for _, x, y, d in out[: sp.max_seeds]]

    def _circles(self, gray: np.ndarray) -> list[tuple[float, float, float]]:
        """`_seeds` for a large ball: Hough circles (by gradient direction, so either polarity) on the decimated frame, strongest first."""
        sp = self.spec
        s = max(1, round(sp.d_min / 16))
        small = cv2.GaussianBlur(cv2.resize(gray, None, fx=1 / s, fy=1 / s, interpolation=cv2.INTER_AREA), (5, 5), 1)
        found = cv2.HoughCircles(
            small,
            cv2.HOUGH_GRADIENT_ALT,
            dp=1.5,
            minDist=sp.d_min / s / 2,
            param1=100,
            param2=0.6,
            minRadius=int(sp.d_min / 2 / s),
            maxRadius=int(np.ceil(sp.d_max / 2 / s)),
        )
        if found is None:
            return []
        return [((float(x) + 0.5) * s - 0.5, (float(y) + 0.5) * s - 0.5, 2 * float(r) * s) for x, y, r in found[0][: sp.max_seeds]]

    def _refine(self, gray: np.ndarray, cx: float, cy: float, d0: float, pol: str, mode: str, tol: float) -> Detection | None:
        sp = self.spec
        H, W = gray.shape
        r0 = d0 / 2
        rmax = 1.5 * r0 + 6
        x0, y0 = max(0, int(cx - rmax - 2)), max(0, int(cy - rmax - 2))
        x1, y1 = min(W, int(cx + rmax + 3)), min(H, int(cy + rmax + 3))
        if x1 - x0 < 8 or y1 - y0 < 8:
            return None
        patch = gray[y0:y1, x0:x1].astype(np.float32)
        nb, nr = int(np.ceil(rmax / 0.5)), sp.rays
        dr = rmax / nb
        polar = cv2.warpPolar(patch, (nb, nr), (cx - x0, cy - y0), rmax, cv2.INTER_LINEAR | cv2.WARP_POLAR_LINEAR)
        sx = sp.edge_sigma / dr
        polar = cv2.GaussianBlur(polar, (_odd(6 * sx), 1), sx)
        e = np.gradient(polar, axis=1) / dr
        e = -e if pol == "bright" else e
        out = e[:, min(int(1.3 * r0 / dr) + 2, nb - 6) :]  # past the limb: background, so its derivative is the noise's
        sig = max(1.4826 * float(np.median(np.abs(out - np.median(out)))), 0.3)
        lo, hi = max(int(0.6 * r0 / dr), 2), min(int(1.45 * r0 / dr) + 1, nb - 2)
        if hi - lo < 4:
            return None
        seg = e[:, lo:hi]
        j = seg.argmax(1)
        rows = np.arange(nr)
        j = np.clip(j, 1, seg.shape[1] - 2)
        a, b, c = seg[rows, j - 1], seg[rows, j], seg[rows, j + 1]
        den = a - 2 * b + c
        off = np.where(den < -1e-9, 0.5 * (a - c) / np.where(den < -1e-9, den, -1), 0.0)
        r = (lo + j + np.clip(off, -1, 1)) * dr
        ang = 2 * np.pi * rows / nr
        pts = np.column_stack([cx + r * np.cos(ang), cy + r * np.sin(ang)])
        inside = (pts[:, 0] >= 1) & (pts[:, 0] <= W - 2) & (pts[:, 1] >= 1) & (pts[:, 1] <= H - 2)
        ok = inside & (b > max(5 * sig, 0.5 * sp.min_contrast / 2))
        if ok.sum() < max(8, nr // 3):
            return None
        fit, keep = ellipse.robust(pts[ok])
        if fit is None or keep.sum() < max(8, nr // 3):
            return None
        rms = float(np.sqrt(np.mean(ellipse.residual(pts[ok][keep], fit) ** 2)))
        ecx, ecy, ea, eb, phi = fit
        ea, eb = ea + sp.edge_bias, eb + sp.edge_bias
        d_fit = 2 * eb
        if ea / eb > 3.5 or abs(d_fit - d0) > tol * d0 or not (0.6 * sp.d_min <= d_fit <= 1.2 * sp.d_max):
            return None
        snr = float(np.median(b[ok][keep]) / sig)
        conf = float(keep.sum() / max(inside.sum(), 1) * min(1.0, snr / 4) / (1 + (rms / (0.6 + 0.012 * d_fit)) ** 3))
        ctr = np.array([ecx + 0.5, ecy + 0.5])
        px = ctr
        if self.f is not None and self.c0 is not None:
            px = np.array(ellipse.center_of((ctr[0], ctr[1], ea, eb, phi), self.f, *self.c0))
        return Detection(px, d_fit, conf, ctr, (2 * ea, d_fit), int(keep.sum()), int(inside.sum()), snr, rms, mode, pol, float(np.degrees(phi)))
