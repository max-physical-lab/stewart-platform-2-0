"""Find the ball in a gray frame: a pixel, an apparent diameter and how far to trust them. The ball is found by what a
sphere is, not by what happens to be behind it: nothing below assumes the ball is brighter or darker than its
surroundings, anywhere along its outline (it may be both: a ball across a window's edge).

Two steps. **Acquire** (no prior): seeds where a ball-sized round thing may be (Hough circles for a ball that fills much
of the frame, top-hat/black-hat blobs for a small one). **Refine** (a seed, or the last frame's ball moved to now:
**track**, which skips the acquisition and is the common case): the image gradient is sampled along `rays` rays from the
seed, and on each ray the edge taken is the one near the expected radius whose gradient lies along the ray, of either sign
(a straight edge of the background crossing the ray does not); a robust ellipse fit (vision/ellipse.py: a printed marker
over the limb, the glare, a stray edge fall out as outliers), then once more close around that ellipse. Kept if it is a
sphere's outline: round for its place in the frame (a sphere seen θ off the axis images to an ellipse of axis ratio
1/cos θ), of a ball's size, its edge found most of the way round. The sphere's own center is read off the ellipse's cone
(it is not the ellipse's center), so `px` is `Camera.project`'s and `d_px` (the outline's minor axis) `Camera.diameter`'s.
An edge fit rather than a centroid: it does not shrink with the Lambert limb darkening, nor care that a marker cuts a hole
in the disc, and blur widens the edge symmetrically. Confidence = inlier fraction × edge strength against the noise inside
the ball × ellipse residual.

Coordinates in and out: the model's (pixel i covers [i, i+1), vision/synth.py), converted from OpenCV's (center at i)
here and nowhere else.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import cv2
import numpy as np

from . import ellipse


@dataclass(frozen=True)
class DetectorSpec:
    polarity: str = (
        "bright"  # ball brighter than what is behind it ("bright"), darker ("dark"), or "either" (both searched)
    )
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
    max_round: float = (
        1.2  # outline's axis ratio × cos θ (θ off the axis; 1 for a sphere): a hand's 1.4 was taken for the ball
    )
    d_expect: float = (
        0.0  # px: the apparent diameter of the ball most likely there (0: none): a ball about that size is taken first
    )


TRIPLES = np.random.default_rng(0).random(
    (160, 3)
)  # the RANSAC's samples (fixed: a frame is read the same way every time)
ALIGN = np.cos(
    np.radians(35)
)  # an edge of the outline has its gradient within this of the ray (the seed's offset bends it)
GAP = np.radians(150)  # the widest arc of the outline that may be missing
FAINT_SIGMAS = 3.0  # where a track finds no outline of strong edges (min_contrast), one is looked for in every edge over this many noise sigmas:
# a white ball on a lit ceiling is fainter than any fixed gray floor, and dimples and lamp streaks were fitted instead (REAL 2026-12-14, #1016).
# Never in a search: with no prior to hold it, faint edges make a ball of the expected size out of the background (REAL 2026-12-14, #1032)
# The camera sharpens its picture (its own control is at its least, 0): 3 px to either side of the ball's limb lies a second edge of the other
# sign, outside of 0.15-0.26 of the limb's strength (10-90 % of 4919 limb edges in 60 full-size REAL pictures), inside of up to 0.17 (99 %). Strong
# enough to be as good as the limb, it was taken for a part of the outline in some frames, and the ball hopped 0.5 mm and back (#2019).
HALO_PX = 5.0  # px along a ray: how near a stronger edge an edge can be that one's halo
HALO = 0.3  # of the stronger one's strength: the measured halo is under it (96 % outside, 99.8 % inside). Not more: a faint limb beside a strong
# edge of the plate must stay the ball's, or the outline runs along the plate's
HOUGH_D = 40.0  # px: a spec whose smallest ball is at least this acquires by Hough circles. The hat filters need a background that is
# flat across a kernel wider than the ball; a tennis ball near the lens (300 px) against a ceiling panel and a wall gave no seed at all
# (REAL 2026-12-12). Hough by gradient direction on the frame decimated to d_min ≈ 24 px: 98.5 % of balls on random backgrounds
# get a seed (2026-12-12; 95 % at ≈ 16 px). Under it, a ball is a few px across decimated: the hats.
NEAR = (0.75, 1.3)  # × d_expect: the sizes searched at ACQUIRE_CONF (others at OTHER_CONF)
ACQUIRE_CONF = (
    0.55  # a first acquisition of the expected size needs at least this (a track keeps min_conf): the printed
    # marker board alone answered circles at 0.51-0.53 (board-still search false 56.5%, #1095), which CONFIRM
    # cannot refuse (a still board repeats itself). Measured on the whole eval set (detecteval 2026-12-17):
    # clears board-still to 0 false; wh-bright pays search miss +4.6 pts, sensor hit -3.6 (CI includes 0);
    # 0.60/0.65 cost wh-bright far more for the same gain.
)
STILL_PX = (
    3.0  # px: an outline within this of a spot is the spot (the detector's noise on a still outline is under 1 px)
)
OTHER_CONF = (
    0.65  # a ball of another size needs this much: less like the one expected, more evidence. The room is full of
)
# round things of any size (the rig's own center ring scored 0.45–0.55 REAL 2026-12-12; a ball in the open 0.75–1)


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


def _polar(turn: np.ndarray, a: float, b: float) -> np.ndarray:
    """An ellipse's radius (semi axes a, b) at angles `turn` from a's direction."""
    return 1 / np.hypot(np.cos(turn) / a, np.sin(turn) / b)


def _mid_radius(e: tuple[float, float, float, float, float], s: np.ndarray, ang: np.ndarray) -> np.ndarray:
    """The radius at angle `ang` (from `e`'s center) where a ball swept by `s` over the exposure covers half:
    the measure of the swept positions covering the point is 1/2. A sharp edge's gradient peaks there; a smeared
    edge's gradient is a plateau whose midpoint it is, so it is where a centroid of that plateau falls."""
    _, _, a, b, phi = e
    c, sn = np.cos(phi), np.sin(phi)
    wx, wy = np.cos(ang) * c + np.sin(ang) * sn, -np.cos(ang) * sn + np.sin(ang) * c  # the ray, in the ellipse's frame
    sx, sy = s[0] * c + s[1] * sn, -s[0] * sn + s[1] * c  # the smear, likewise
    A = (sx / a) ** 2 + (sy / b) ** 2
    D = wx * sx / a**2 + wy * sy / b**2
    E = (wx / a) ** 2 + (wy / b) ** 2
    P = 4 * (D * D - A * E)  # (discriminant of At² + Bt + C ≤ 0 at radius r: 4A + P·r²)
    lo, hi = np.zeros_like(E), 1.5 / np.sqrt(E)
    for _ in range(12):  # (a tenth of a px on a ball-sized bracket)
        r = 0.5 * (lo + hi)
        sq = np.sqrt(np.maximum(4 * A + P * r * r, 0.0))
        cov = np.clip(
            np.minimum((2 * r * D + sq) / (2 * A), 0.5) - np.maximum((2 * r * D - sq) / (2 * A), -0.5), 0, None
        )
        lo = np.where(cov > 0.5, r, lo)
        hi = np.where(cov > 0.5, hi, r)
    return 0.5 * (lo + hi)


def _ransac_circle(
    pts: np.ndarray, strength: np.ndarray, cx: float, cy: float, r0: float, unstretch: np.ndarray
) -> np.ndarray | None:
    """Of the edge candidates (rays × k × 2), those on the outline of a sphere of about radius r0 about (cx, cy) that the
    most rays have one on (at most one point a ray, the nearest); None: no such outline has a third of the rays.
    `unstretch` (2 × 2) makes the sphere's ellipse at that place a circle again (`Detector._shape`)."""
    have = np.isfinite(strength)
    seen, pts = pts, (pts - (cx, cy)) @ unstretch + (cx, cy)
    some = pts[have]
    if len(some) < 8:
        return None
    a, b, c = some[(TRIPLES * len(some)).astype(int).T]
    sq = [p[:, 0] ** 2 + p[:, 1] ** 2 for p in (a, b, c)]
    den = 2 * (a[:, 0] * (b[:, 1] - c[:, 1]) + b[:, 0] * (c[:, 1] - a[:, 1]) + c[:, 0] * (a[:, 1] - b[:, 1]))
    den = np.where(np.abs(den) < 1e-9, np.nan, den)
    ux = (sq[0] * (b[:, 1] - c[:, 1]) + sq[1] * (c[:, 1] - a[:, 1]) + sq[2] * (a[:, 1] - b[:, 1])) / den
    uy = (sq[0] * (c[:, 0] - b[:, 0]) + sq[1] * (a[:, 0] - c[:, 0]) + sq[2] * (b[:, 0] - a[:, 0])) / den
    r = np.hypot(a[:, 0] - ux, a[:, 1] - uy)
    ok = (r > 0.75 * r0) & (r < 1.3 * r0) & (np.hypot(ux - cx, uy - cy) < 0.5 * r0)
    if not ok.any():
        return None
    ux, uy, r = ux[ok], uy[ok], r[ok]
    dist = np.abs(
        np.hypot(pts[None, :, :, 0] - ux[:, None, None], pts[None, :, :, 1] - uy[:, None, None]) - r[:, None, None]
    )
    dist = np.where(have[None], dist, np.inf)
    tol = max(3.0, 0.07 * r0)  # (an ellipse of the roundness allowed stays inside it)
    near = dist.min(2)  # hypotheses × rays
    cost = np.minimum(near / tol, 1.0).sum(1)  # (MSAC: the closer the inliers the better, not only the more)
    i = int(cost.argmin())
    rows = np.flatnonzero(near[i] < tol)
    if len(rows) < max(8, len(pts) // 3):
        return None
    return seen[rows, dist[i][rows].argmin(1)]


def _decoy(det: Detection, decoys: np.ndarray | None, spots=()) -> bool:
    if any(np.hypot(det.px[0] - u, det.px[1] - v) <= STILL_PX for u, v, *_ in spots):
        return True
    if decoys is None or len(decoys) == 0:
        return False
    near = np.hypot(*(decoys[:, :2] - det.px).T) < 0.5 * decoys[:, 2]
    return bool(np.any(near & (np.abs(decoys[:, 2] - det.d_px) < 0.3 * decoys[:, 2])))


class Detector:
    def __init__(
        self, spec: DetectorSpec = DetectorSpec(), f: float | None = None, principal: tuple[float, float] | None = None
    ):
        """f, principal (px): the lens (hw/camera.py): without them `px` is the ellipse's center."""
        self.spec, self.f, self.c0 = spec, f, principal
        ang = 2 * np.pi * np.arange(spec.rays) / spec.rays
        self._ang, self._cos, self._sin = ang, np.cos(ang).astype(np.float32), np.sin(ang).astype(np.float32)

    def detect(
        self,
        gray: np.ndarray,
        prior: Sequence[float] | None = None,
        decoys: np.ndarray | None = None,
        spots=(),
        inside=None,
    ) -> Detection | None:
        """The ball in gray (uint8, h × w); `prior` (u, v, d px: the ball where it should be now; optional su, sv px: how far
        it moves while the shutter is open, so a smeared ball is fitted as the swept outline it is) tracks instead of searching.
        `decoys` (k × 3: u, v, d px): things known not to be the ball (the plate's printed markers where the host believes
        the plate is): a candidate centered on one (within half its diameter) and of its size (within 30 %) is dropped,
        which a dark ball against a lit ceiling needs (a marker is as round and as dark as it). `spots` ((u, v, …) px): where the
        room shows something ball-like (vision/still.py): only a candidate within STILL_PX of one is dropped.
        `inside` (a searched candidate -> bool): a search drops candidates it rejects (host/served/realball.py's
        plate restriction, #1170); a track is not asked (the ball was already told)."""
        pols = ("bright", "dark") if self.spec.polarity == "either" else (self.spec.polarity,)
        if prior is not None:
            smear = np.asarray(prior[3:5], float) if len(prior) > 4 else None
            det = self._refine(gray, prior[0] - 0.5, prior[1] - 0.5, prior[2], "track", self.spec.track_margin, smear)
            if det is not None and det.conf >= self.spec.min_conf and not _decoy(det, decoys, spots):
                return det
        passes = pols if self.spec.d_min < HOUGH_D else pols[:1]  # (Hough seeds take either polarity at once)
        seeds = [seed for pol in passes for seed in self._seeds(gray, pol, decoys)]
        return self._best(gray, seeds, decoys, spots, inside)

    def _best(
        self,
        gray: np.ndarray,
        seeds: list[tuple[float, float, float]],
        decoys: np.ndarray | None,
        spots=(),
        inside=None,
    ) -> Detection | None:
        """The most confident ball the seeds refine to, every size compared together (#1040: the
        near-size tier used to be accepted at min_conf sight unseen, so a marginal expected-size
        circle beat a clear ball of another size); a seed's size only sets the gate it must pass,
        and a 0.99 ends the search (nothing left to beat it)."""
        e = self.spec.d_expect
        best: Detection | None = None
        for cx, cy, d in seeds:
            det = self._refine(gray, cx, cy, d, "acquire", 0.5)
            if det is None or _decoy(det, decoys, spots) or (inside is not None and not inside(det)):
                continue
            gate = (
                max(self.spec.min_conf, ACQUIRE_CONF)
                if e > 0 and NEAR[0] * e <= d <= NEAR[1] * e
                else max(self.spec.min_conf, OTHER_CONF if e > 0 else 0.0)
            )
            if det.conf >= gate and (best is None or det.conf > best.conf):
                best = det
                if det.conf >= 0.99:
                    break
        return best

    def _seeds(self, gray: np.ndarray, pol: str, decoys: np.ndarray | None = None) -> list[tuple[float, float, float]]:
        """(x, y, d) in OpenCV pixels of round ball-sized blobs, roundest and biggest first."""
        if self.spec.d_min >= HOUGH_D:
            return self._circles(gray)
        s, sp = self.spec.scale, self.spec
        small = cv2.resize(gray, None, fx=1 / s, fy=1 / s, interpolation=cv2.INTER_AREA) if s > 1 else gray
        k = cv2.getStructuringElement(cv2.MORPH_RECT, (_odd(sp.d_max * 1.1 / s),) * 2)
        th8 = np.asarray(
            cv2.morphologyEx(small, cv2.MORPH_TOPHAT if pol == "bright" else cv2.MORPH_BLACKHAT, k), dtype=np.uint8
        )  # 0..255
        med = _median_counts(np.bincount(th8.ravel(), minlength=256))  # == np.median of the float32 values, exact
        dev2 = np.abs(2 * th8.astype(np.int16) - round(2 * med)).astype(
            np.int16, copy=False
        )  # 2·|th − med|: an integer, median exact too
        sig = 1.4826 * (_median_counts(np.bincount(dev2.ravel())) / 2.0)
        th = th8.astype(np.float32)
        mask = (th > max(med + sp.k_sigma * max(sig, 0.5), 0.5 * sp.min_contrast)).astype(np.uint8)
        for u, v, dd in (
            decoys if decoys is not None else ()
        ):  # known non-balls cut out first: a marker touching a ball must not join it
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
        s = max(1, round(sp.d_min / 24))
        small = cv2.GaussianBlur(cv2.resize(gray, None, fx=1 / s, fy=1 / s, interpolation=cv2.INTER_AREA), (5, 5), 1)
        found = cv2.HoughCircles(
            small,
            cv2.HOUGH_GRADIENT_ALT,
            dp=1.5,
            minDist=sp.d_min / s / 2,
            param1=100,
            param2=0.45,
            minRadius=int(sp.d_min / 2 / s),
            maxRadius=int(np.ceil(sp.d_max / 2 / s)),
        )
        if found is None:
            return []
        return [
            ((float(x) + 0.5) * s - 0.5, (float(y) + 0.5) * s - 0.5, 2 * float(r) * s)
            for x, y, r in found[0][: sp.max_seeds]
        ]

    def _shape(self, cx: float, cy: float) -> tuple[float, float]:
        """(k, φ): a sphere's outline about image point (cx, cy) is a circle stretched k = 1/cos θ (θ off the axis) along
        the direction φ from the principal point."""
        if self.f is None or self.c0 is None:
            return 1.0, 0.0
        dx, dy = cx + 0.5 - self.c0[0], cy + 0.5 - self.c0[1]
        return float(np.hypot(self.f, np.hypot(dx, dy)) / self.f), float(np.arctan2(dy, dx))

    def _refine(
        self, gray: np.ndarray, cx: float, cy: float, d0: float, mode: str, tol: float, smear: np.ndarray | None = None
    ) -> Detection | None:
        sp = self.spec
        H, W = gray.shape
        r0 = d0 / 2
        half = int(1.6 * self._shape(cx, cy)[0] * r0 + 8)
        x0, y0 = max(0, int(cx) - half), max(0, int(cy) - half)
        x1, y1 = min(W, int(cx) + half + 1), min(H, int(cy) + half + 1)
        if x1 - x0 < 8 or y1 - y0 < 8:
            return None
        patch = cv2.GaussianBlur(gray[y0:y1, x0:x1].astype(np.float32), (0, 0), sp.edge_sigma)
        grad = (cv2.Sobel(patch, cv2.CV_32F, 1, 0, scale=1 / 8), cv2.Sobel(patch, cv2.CV_32F, 0, 1, scale=1 / 8))
        sig = self._noise(grad, cx - x0, cy - y0, r0)
        best = None
        strong = max(4 * sig, sp.min_contrast / 8)  # gray levels per px
        for floor in (strong, FAINT_SIGMAS * sig) if mode == "track" else (strong,):
            det = self._outline(grad, (x0, y0), (cx, cy), d0, sig, floor, mode, tol, gray.shape, smear)
            if det is not None and (best is None or det.conf > best.conf):
                best = det
            if best is not None and best.conf >= sp.min_conf:
                break
        return best

    def _outline(
        self,
        grad: tuple[np.ndarray, np.ndarray],
        origin: tuple[int, int],
        seed: tuple[float, float],
        d0: float,
        sig: float,
        floor: float,
        mode: str,
        tol: float,
        shape: tuple[int, ...],
        smear: np.ndarray | None = None,
    ) -> Detection | None:
        """The sphere's outline among the edges over `floor` (grad: the patch at `origin` of a frame of `shape`), around `seed` of diameter `d0`.
        `smear` (px, how far the ball moves over the exposure; None or under 2 px: read as a sharp one): the edge on each ray is
        the plateau's centroid, and the fitted outline is the swept ball's, so its middle is the one answer."""
        sp = self.spec
        H, W = shape
        (x0, y0), (cx, cy) = origin, seed
        r0 = d0 / 2
        slen = float(np.hypot(*smear)) if smear is not None else 0.0
        swept = slen >= 2.0
        first = self._first_fit(grad, cx - x0, cy - y0, r0, floor, self._shape(cx, cy))
        if first is None:
            return None
        ex, ey, a, b, phi = first  # once more, close around the ellipse found
        rad = _polar(self._ang - phi, a, b).astype(np.float32)
        pad = min(0.55, max(0.12, slen / (2 * b) + 0.08)) if swept else 0.12  # (hold the whole smear)
        pts, strength = self._edges(
            grad, ex, ey, rad, (1 - pad, 1 + pad), 0.07, floor * 0.6, 1, swept
        )  # (a narrow window: fainter counts)
        pts, strength = pts[:, 0], strength[:, 0]
        ok = (
            np.isfinite(strength)
            & (pts[:, 0] >= 1 - x0)
            & (pts[:, 0] <= W - 2 - x0)
            & (pts[:, 1] >= 1 - y0)
            & (pts[:, 1] <= H - 2 - y0)
        )
        if ok.sum() < max(8, sp.rays // 3):
            return None
        fit, keep = ellipse.robust(pts[ok])
        if fit is None or keep.sum() < max(8, sp.rays // 3):
            return None
        on = pts[ok][keep]
        if swept:
            assert smear is not None
            base = pts[ok]  # (move each plateau centroid from the swept outline onto the ellipse it came from)
            ang = np.arctan2(base[:, 1] - fit[1], base[:, 0] - fit[0])
            shift = _polar(ang - fit[4], fit[2], fit[3]) - _mid_radius(fit, smear, ang)
            moved = base + shift[:, None] * np.column_stack([np.cos(ang), np.sin(ang)])
            fitted, kept = ellipse.robust(moved, iters=2)
            if fitted is not None and kept.sum() >= max(8, sp.rays // 3):
                fit, keep, on = fitted, kept, moved[kept]
        at = (fit[0] + x0, fit[1] + y0, fit[2] + sp.edge_bias, fit[3] + sp.edge_bias, fit[4])  # in the frame
        if not self._spheres_outline(at, on + (x0, y0), d0, tol):
            return None
        ecx, ecy, ea, eb, phi = at
        xs, ys = self._cos * rad + ex, self._sin * rad + ey
        inside = int(((xs >= 1 - x0) & (xs <= W - 2 - x0) & (ys >= 1 - y0) & (ys <= H - 2 - y0)).sum())
        rms = float(np.sqrt(np.mean(ellipse.residual(on, fit) ** 2)))
        snr = float(np.median(strength[ok][keep]) / sig)
        conf = float(
            min(keep.sum() / max(inside, 1), 1.0) * min(1.0, snr / 4) / (1 + (rms / (0.6 + 0.012 * 2 * eb)) ** 3)
        )
        ctr = np.array([ecx + 0.5, ecy + 0.5])
        px = ctr
        if self.f is not None and self.c0 is not None:
            px = np.array(ellipse.center_of((ctr[0], ctr[1], ea, eb, phi), self.f, *self.c0))
        return Detection(
            px, 2 * eb, conf, ctr, (2 * ea, 2 * eb), int(keep.sum()), inside, snr, rms, mode, float(np.degrees(phi))
        )

    def _noise(self, grad: tuple[np.ndarray, np.ndarray], cx: float, cy: float, r0: float) -> float:
        """σ of a gradient component, from inside the ball, the one place the background cannot change, or the whole patch's
        where that is quieter (a small ball's inside is its own blurred edge)."""
        inner, _ = self._radial(
            grad, cx, cy, r0 * np.linspace(0.15, 0.7, 24, dtype=np.float32)[None, :].repeat(self.spec.rays, 0)
        )
        return max(min(1.4826 * float(np.median(np.abs(inner))), float(np.median(np.hypot(*grad))) / 1.18), 0.3)

    def _first_fit(
        self,
        grad: tuple[np.ndarray, np.ndarray],
        cx: float,
        cy: float,
        r0: float,
        floor: float,
        shape: tuple[float, float],
    ) -> tuple[float, float, float, float, float] | None:
        """The ellipse near a rough seed: two candidates a ray, and the sphere's outline there (`_shape`) most rays agree on."""
        sp = self.spec
        stretch, along = shape
        rad = _polar(self._ang - along, stretch * r0, r0).astype(np.float32)
        pts, strength = self._edges(grad, cx, cy, rad, (0.6, 1.45), 0.2, floor, 2)
        turned = np.array([[np.cos(along), -np.sin(along)], [np.sin(along), np.cos(along)]])
        near = _ransac_circle(pts, strength, cx, cy, r0, turned @ np.diag([1 / stretch, 1.0]) @ turned.T)
        first = None if near is None else ellipse.fit(near)
        if (
            first is None
            or first[2] > 0.75 * sp.d_max
            or first[3] < 0.25 * sp.d_min
            or np.hypot(first[0] - cx, first[1] - cy) > r0
        ):
            return None
        return first

    def _spheres_outline(
        self, e: tuple[float, float, float, float, float], on: np.ndarray, d0: float, tol: float
    ) -> bool:
        """Is the ellipse `e` (frame pixels, its edge found at `on`) a sphere's outline of about the size looked for?"""
        sp = self.spec
        ecx, ecy, ea, eb, _ = e
        off = (
            1.0
            if self.f is None or self.c0 is None
            else self.f / float(np.hypot(self.f, np.hypot(ecx + 0.5 - self.c0[0], ecy + 0.5 - self.c0[1])))
        )  # cos θ
        if (
            ea / eb * off > sp.max_round
            or abs(2 * eb - d0) > tol * d0
            or not 0.6 * sp.d_min <= 2 * eb <= 1.2 * sp.d_max
        ):
            return False
        turns = np.sort(np.arctan2(on[:, 1] - ecy, on[:, 0] - ecx))
        return max(np.diff(turns).max(), turns[0] + 2 * np.pi - turns[-1]) <= GAP

    def _radial(
        self, grad: tuple[np.ndarray, np.ndarray], cx: float, cy: float, r: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        """The gradient along each ray from (cx, cy) at radii r (rays × samples): (its part along the ray, its size)."""
        xs = (cx + r * self._cos[:, None]).astype(np.float32)
        ys = (cy + r * self._sin[:, None]).astype(np.float32)
        gx, gy = (cv2.remap(g, xs, ys, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT) for g in grad)
        return gx * self._cos[:, None] + gy * self._sin[:, None], np.hypot(gx, gy)

    def _edges(
        self,
        grad: tuple[np.ndarray, np.ndarray],
        cx: float,
        cy: float,
        rad: np.ndarray,
        span: tuple[float, float],
        width: float,
        floor: float,
        best: int,
        centroid: bool = False,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Per ray, the `best` likeliest places of the outline's edge within `span` × rad (rays,) of (cx, cy): (points,
        rays × best × 2; strength, rays × best, NaN where there is none). Either sign of step, along the ray, and not the halo
        of a stronger edge; strong enough is strong enough (a background edge is not preferred for being brighter),
        then the nearer to rad the better (`width`: a fraction of it). `centroid` (a smeared ball): the place is the
        centroid of the gradient's plateau about the peak, not the peak: on a plateau the peak is anywhere along it."""
        u = np.linspace(*span, int(np.ceil((span[1] - span[0]) * float(rad.max()) / 0.5)) + 2, dtype=np.float32)
        radial, size = self._radial(grad, cx, cy, rad[:, None] * u)
        s = np.abs(radial)
        near = np.ones((1, 2 * int(np.ceil(HALO_PX / float(rad.max() * (u[1] - u[0])))) + 1), np.uint8)
        rise, fall = (cv2.dilate(np.maximum(sign * radial, 0), near) for sign in (1, -1))
        halo = s < HALO * np.where(radial > 0, fall, rise)
        mid = s[:, 1:-1]
        edge = (mid >= s[:, :-2]) & (mid > s[:, 2:]) & (mid >= ALIGN * size[:, 1:-1]) & (mid > floor) & ~halo[:, 1:-1]
        score = np.where(edge, np.minimum(mid / (4 * floor), 1) * np.exp(-0.5 * ((u[1:-1] - 1) / width) ** 2), 0)
        rows = np.arange(len(rad))
        rsamp = rad[:, None] * u[None, :] if centroid else None
        pts = np.empty((len(rad), best, 2))
        strength = np.full((len(rad), best), np.nan)
        for k in range(best):
            j = score.argmax(1) + 1
            found = score[rows, j - 1] > 0
            a, b, c = s[rows, j - 1], s[rows, j], s[rows, j + 1]
            den = a - 2 * b + c
            off = np.where(den < -1e-9, 0.5 * (a - c) / np.where(den < -1e-9, den, -1), 0.0)
            r = rad * (u[j] + np.clip(off, -1, 1) * (u[1] - u[0]))
            if centroid:
                b = s[rows, j]
                w = np.maximum(s - 0.5 * b[:, None], 0)
                idx = np.arange(s.shape[1])[None, :]
                left = np.where((w <= 0) & (idx <= j[:, None]), idx, -1).max(1)
                right = np.where((w <= 0) & (idx >= j[:, None]), idx, s.shape[1]).min(1)
                w = np.where((idx > left[:, None]) & (idx < right[:, None]), w, 0)
                cen = (rsamp * w).sum(1) / np.maximum(w.sum(1), 1e-12)
                r = np.where(found & (w.sum(1) > 0), cen, r)
            pts[:, k] = np.column_stack([cx + r * self._cos, cy + r * self._sin])
            strength[found, k] = b[found]
            score[rows, j - 1] = 0  # (a local maximum: the next one is another edge)
        return pts, strength
