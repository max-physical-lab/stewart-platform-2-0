"""Find the ball in a gray frame and estimate how far to trust its position and apparent diameter.

Acquire seeds by gradient Hough voting for large balls or top-hat/black-hat blobs for small ones. A track starts
at the previous sighting extrapolated to now. From each seed sample edges of either polarity along rays. RANSAC
on the locally unstretched points selects the first arc. Sample again near it and robustly fit the sphere's
tangent cone. A free ellipse checks roundness only. `px` is the projection of the sphere's center, `d_px` the
minor axis of its outline (Camera.project and Camera.diameter).

Confidence measures how much of the rim is supported, how well the exposed part agrees, edge strength and the
sensitivity of the center to radial errors. Foreground blocks and matching backgrounds can hide an arc.
A gap showing the background inside the predicted rim counts against it.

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
    k_sigma: float = 6.0  # acquisition threshold in sigmas above the background (hat response or Hough votes)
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
GAP = np.radians(150)  # widest unexplained gap between edges
RIM_BAND = 0.12  # half-width of the final search, as a fraction of the radius
BLACK = 25  # upper end of the measured black foreground (vision/target.py, 0–25 gray levels)
CANNY = 32  # Scharr L2 threshold 100 in Sobel L1 units: 1/4 the gain, mean L1/L2 over directions 4/π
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
    rays: int  # rays whose predicted outline was inside the image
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


def _mid_radius(e: ellipse.Ellipse, s: np.ndarray, ang: np.ndarray) -> np.ndarray:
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


def _arc_edges(
    pts: np.ndarray, strength: np.ndarray, shape: tuple[int, ...], first: ellipse.Ellipse, floor: float, minimum: int
) -> np.ndarray:
    h, w = shape
    ok = np.isfinite(strength) & (pts[:, 0] >= 1) & (pts[:, 0] <= w - 2) & (pts[:, 1] >= 1) & (pts[:, 1] <= h - 2)
    # On a strong rim, accept sub-threshold peaks only within the fit's noise floor.
    # Otherwise noise in a featureless gap pulls the center off the visible arc.
    if np.count_nonzero(strength >= 4 * floor) >= minimum:
        ok &= (strength >= floor) | (np.abs(ellipse.residual(pts, first)) <= 0.6)
    return ok


def _fit_rim(
    pts: np.ndarray, lens: ellipse.Lens | None, minimum: int, smear: np.ndarray | None
) -> tuple[ellipse.Ellipse, np.ndarray, np.ndarray] | None:
    """Sphere outline, mask and inliers at mid-exposure. Fewer than `minimum` inliers gives no fit."""
    if len(pts) < minimum:
        return None
    fit, keep = ellipse.robust(pts, lens=lens)
    if fit is None or keep.sum() < minimum:
        return None
    if smear is None:
        return fit, keep, pts[keep]
    # The plateau centroids lie on the swept outline. Correct them onto the ellipse they came from.
    ang = np.arctan2(pts[:, 1] - fit[1], pts[:, 0] - fit[0])
    shift = _polar(ang - fit[4], fit[2], fit[3]) - _mid_radius(fit, smear, ang)
    moved = pts + shift[:, None] * np.column_stack([np.cos(ang), np.sin(ang)])
    fit, keep = ellipse.robust(moved, iters=2, lens=lens)
    if fit is None or keep.sum() < minimum:
        return None
    return fit, keep, moved[keep]


def _edge_scale(radius: float) -> float:
    """Edge scatter in pixels that halves confidence on a full outline."""
    return 0.6 + 0.024 * radius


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
    dx = pts[:, :, 0].T - ux[:, None, None]
    dy = pts[:, :, 1].T - uy[:, None, None]
    dist = np.abs(np.sqrt(dx * dx + dy * dy) - r[:, None, None])
    dist = np.where(have.T, dist, np.inf)
    tol = max(3.0, 0.07 * r0)  # (an ellipse of the roundness allowed stays inside it)
    near = dist.min(1)  # hypotheses × rays
    cost = np.minimum(near / tol, 1.0).sum(1)  # (MSAC: the closer the inliers the better, not only the more)
    i = int(cost.argmin())
    rows = np.flatnonzero(near[i] < tol)
    if len(rows) < max(8, len(pts) // 3):
        return None
    return seen[rows, dist[i].argmin(0)[rows]]


def _ring(patch: np.ndarray, e: ellipse.Ellipse, x: np.ndarray, y: np.ndarray, hit: np.ndarray) -> bool:
    """A narrow annulus has two opposite steps of comparable sharpness. A clear shell can have just one."""
    r = np.linspace(0.6, 1.4, int(e[3] * 0.8) + 2, dtype=np.float32)[:, None]
    samples = cv2.remap(patch, e[0] + r * x, e[1] + r * y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    grad = np.diff(samples[:, hit], axis=0)
    rise, fall = grad.max(axis=0), -grad.min(axis=0)
    width = np.abs(grad.argmax(axis=0) - grad.argmin(axis=0))
    paired = (np.minimum(rise, fall) >= (1 - HALO) * np.maximum(rise, fall)) & (np.abs(width - np.median(width)) <= 2)
    return bool(paired.sum() > len(width) / 2)


def _hidden(
    body: np.ndarray, inner: np.ndarray, outer: np.ndarray, hit: np.ndarray, contrast: float, dark: float
) -> np.ndarray:
    """Unseen rim behind a dark block, or a continuation of the ball into a like-colored background."""
    blocked = (inner < dark) & (outer < dark)
    # Illumination varies along the rim. A clear shell's inner edge can differ from the body.
    at = np.flatnonzero(hit)
    missing = np.flatnonzero(~hit)
    expected = np.interp(missing, at, body[hit], period=len(hit))
    ground = np.interp(missing, at, outer[hit], period=len(hit))
    limb = np.interp(missing, at, inner[hit], period=len(hit))
    same = (np.abs(body[missing] - expected) < np.abs(body[missing] - ground)) | (
        np.abs(inner[missing] - limb) < np.abs(inner[missing] - ground)
    )
    blocked[missing] |= same & (np.abs(inner[missing] - outer[missing]) < contrast)
    return ~hit & blocked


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
        circle beat a clear ball of another size); the fitted size sets the gate it must pass,
        and a 0.99 ends the search (nothing left to beat it)."""
        e = self.spec.d_expect
        best: Detection | None = None
        for cx, cy, d in seeds:
            # Hough often splits one off-axis ellipse into several peaks. Only an accepted outline
            # can suppress another seed inside it: the strongest peak alone may be a cover.
            if best is not None and np.hypot(cx + 0.5 - best.center[0], cy + 0.5 - best.center[1]) < best.d_px / 2:
                continue
            det = self._refine(gray, cx, cy, d, "acquire", 0.5)
            if det is None or _decoy(det, decoys, spots) or (inside is not None and not inside(det)):
                continue
            gate = (
                max(self.spec.min_conf, ACQUIRE_CONF)
                if e > 0 and NEAR[0] * e <= det.d_px <= NEAR[1] * e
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
            # Hiding half the disc cuts the area diameter to 71%, but leaves the long chord.
            d = (d + s * max(w, h)) / 2
            out.append((fill * area, (cen[i, 0] + 0.5) * s - 0.5, (cen[i, 1] + 0.5) * s - 0.5, max(d, sp.d_min)))
        out.sort(reverse=True)
        return [(x, y, d) for _, x, y, d in out[: sp.max_seeds]]

    def _circles(self, gray: np.ndarray) -> list[tuple[float, float, float]]:
        """`_seeds` for a large ball: Hough circles (by gradient direction, so either polarity) on the decimated frame, strongest first."""
        sp = self.spec
        s = max(1, round(sp.d_min / 24))
        small = cv2.GaussianBlur(cv2.resize(gray, None, fx=1 / s, fy=1 / s, interpolation=cv2.INTER_AREA), (5, 5), 1)
        # HOUGH_GRADIENT_ALT needs at least 35 of 64 sectors. With ordinary gradient voting, each edge
        # casts two votes per radius. Keep peaks above the local clutter (Poisson sigma), or a printed
        # board sends hundreds of centers into OpenCV's radius search before max_seeds can limit it.
        lo, hi = int(sp.d_min / (2 * s)), int(np.ceil(sp.d_max / (2 * s)))
        edges = cv2.Canny(small, CANNY // 2, CANNY)
        density = cv2.boxFilter(edges, cv2.CV_32F, (2 * hi, 2 * hi), borderType=cv2.BORDER_CONSTANT)
        votes = 2 * (hi - lo + 1) * float(density.max()) / 255
        partial = cv2.HoughCircles(
            small,
            cv2.HOUGH_GRADIENT,
            dp=1,
            minDist=sp.d_min / s / 2,
            param1=CANNY,
            # At a 24 px minimum diameter, 22 votes seeded all 48 half-covered calibration views (16–31 mm radii).
            param2=max(22, votes + sp.k_sigma * np.sqrt(votes)),
            minRadius=lo,
            maxRadius=hi,
        )
        # A full rim can be precise yet too faint or cluttered for a single sharp voting peak.
        full = cv2.HoughCircles(
            small,
            cv2.HOUGH_GRADIENT_ALT,
            dp=1.5,
            minDist=sp.d_min / s / 2,
            param1=100,
            param2=0.45,
            minRadius=lo,
            maxRadius=hi,
        )
        seeds = []
        for found in (full, partial):
            if found is None:
                continue
            for x, y, r in found[0][: sp.max_seeds]:
                u, v, d = (float(x) + 0.5) * s - 0.5, (float(y) + 0.5) * s - 0.5, 2 * float(r) * s
                seeds.append((u, v, d))
                # Two concentric arcs can share a Hough center but only the stronger radius survives.
                if 0.6 * d < sp.d_expect < 1.45 * d and not NEAR[0] * d <= sp.d_expect <= NEAR[1] * d:
                    seeds.append((u, v, sp.d_expect))
        return seeds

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
        # The track predicts the sphere's center. Like Hough, sample about the
        # outline's center, displaced radially by the tangent cone's perspective.
        if mode == "track" and self.f is not None and self.c0 is not None:
            offset = (r0 / self.f) ** 2
            cx += (cx + 0.5 - self.c0[0]) * offset
            cy += (cy + 0.5 - self.c0[1]) * offset
        half = int(1.6 * self._shape(cx, cy)[0] * r0 + 8)
        x0, y0 = max(0, int(cx) - half), max(0, int(cy) - half)
        x1, y1 = min(W, int(cx) + half + 1), min(H, int(cy) + half + 1)
        if x1 - x0 < 8 or y1 - y0 < 8:
            return None
        # A round black cover can win its own Hough peak.
        q = 0.6 * r0
        core = gray[max(0, int(cy - q)) : int(cy + q), max(0, int(cx - q)) : int(cx + q)]
        if core.size and core.max() < BLACK:
            return None
        patch = cv2.GaussianBlur(gray[y0:y1, x0:x1].astype(np.float32), (0, 0), sp.edge_sigma)
        grad = (cv2.Sobel(patch, cv2.CV_32F, 1, 0, scale=1 / 8), cv2.Sobel(patch, cv2.CV_32F, 0, 1, scale=1 / 8))
        sig = self._noise(grad, cx - x0, cy - y0, r0)
        best = None
        strong = max(4 * sig, sp.min_contrast / 8)  # gray levels per px
        for floor in (strong, FAINT_SIGMAS * sig) if mode == "track" else (strong,):
            det = self._outline(grad, (x0, y0), (cx, cy), d0, sig, floor, mode, tol, patch, smear)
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
        patch: np.ndarray,
        smear: np.ndarray | None = None,
    ) -> Detection | None:
        """The sphere's outline among the edges over `floor` (grad: the patch at `origin` of a frame), around `seed` of diameter `d0`.
        `smear` (px, how far the ball moves over the exposure; None or under 2 px: read as a sharp one): the edge on each ray is
        the plateau's centroid, and the fitted outline is the swept ball's, so its middle is the one answer."""
        sp = self.spec
        (x0, y0), (cx, cy) = origin, seed
        r0 = d0 / 2
        slen = float(np.hypot(*smear)) if smear is not None else 0.0
        swept = slen >= 2.0
        lens = None if self.f is None or self.c0 is None else (self.f, self.c0[0] - x0 - 0.5, self.c0[1] - y0 - 0.5)
        first = self._first_fit(grad, cx - x0, cy - y0, r0, floor, self._shape(cx, cy), lens, mode)
        if first is None:
            return None
        ex, ey, a, b, phi = first  # once more, close around the ellipse found
        rad = _polar(self._ang - phi, a, b).astype(np.float32)
        pad = min(0.55, max(RIM_BAND, slen / (2 * b) + 0.08)) if swept else RIM_BAND  # (hold the whole smear)
        pts, strength = self._edges(
            grad, ex, ey, rad, (1 - pad, 1 + pad), 0.07, floor * 0.6, 1, swept
        )  # (a narrow window: fainter counts)
        pts, strength = pts[:, 0], strength[:, 0]
        minimum = max(8, sp.rays // 3)
        ok = _arc_edges(pts, strength, patch.shape, first, floor, minimum)
        result = _fit_rim(pts[ok], lens, minimum, smear if swept else None)
        if result is None:
            return None
        fit, keep, on = result
        ecx, ecy, ea, eb, phi = fit[0] + x0, fit[1] + y0, fit[2] + sp.edge_bias, fit[3] + sp.edge_bias, fit[4]
        if abs(2 * eb - d0) > tol * d0 or not 0.6 * sp.d_min <= 2 * eb <= 1.2 * sp.d_max:
            return None
        free = ellipse.fit(on)
        if free is None or free[2] / free[3] > sp.max_round * ea / eb:
            return None
        ok[ok] = keep
        peak = float(np.median(strength[ok]))
        residual = np.zeros(len(ok))
        residual[ok] = ellipse.residual(on, fit)
        rms = float(np.sqrt(np.mean(residual[ok] ** 2)))
        snr = peak / sig
        inside, evidence = self._support(patch, fit, ok, strength, peak, rms, residual, mode)
        if evidence <= 0:
            return None
        conf = evidence * min(1.0, snr / 4)
        ctr = np.array([ecx + 0.5, ecy + 0.5])
        px = ctr
        if self.f is not None and self.c0 is not None:
            px = np.array(ellipse.center_of((ctr[0], ctr[1], ea, eb, phi), self.f, *self.c0))
        return Detection(
            px, 2 * eb, conf, ctr, (2 * ea, 2 * eb), int(keep.sum()), inside, snr, rms, mode, float(np.degrees(phi))
        )

    def _noise(self, grad: tuple[np.ndarray, np.ndarray], cx: float, cy: float, r0: float) -> float:
        """σ of a gradient component inside the disc or across the patch, whichever is quieter."""
        radii = 0.15 * r0 + np.arange(max(2, int(np.ceil(0.55 * r0))), dtype=np.float32)
        inner, _ = self._radial(grad, cx, cy, radii[None, :].repeat(self.spec.rays, 0))
        # Remove the slope of a shaded ball. Compare gradients one pixel apart,
        # the span of the two samples bracketing a peak in _edges.
        inner = np.diff(inner, axis=1) / np.sqrt(2.0)
        # Adjacent derivatives share the blur and Sobel footprint. Sampling every fourth pixel keeps
        # the noise estimate cheaper than the fit even on a large near-field ball.
        patch = cv2.magnitude(grad[0][::4, ::4], grad[1][::4, ::4])
        return max(min(1.4826 * float(np.median(np.abs(inner))), float(np.median(patch)) / 1.18), 0.3)

    def _first_fit(
        self,
        grad: tuple[np.ndarray, np.ndarray],
        cx: float,
        cy: float,
        r0: float,
        floor: float,
        shape: tuple[float, float],
        lens: ellipse.Lens | None,
        mode: str,
    ) -> ellipse.Ellipse | None:
        """The ellipse near a rough seed: two candidates a ray, and the sphere's outline there (`_shape`) most rays agree on."""
        sp = self.spec
        stretch, along = shape
        rad = _polar(self._ang - along, stretch * r0, r0).astype(np.float32)
        width = 0.07 if mode == "track" else 0.2
        pts, strength = self._edges(grad, cx, cy, rad, (0.6, 1.45), width, floor, 2)
        turned = np.array([[np.cos(along), -np.sin(along)], [np.sin(along), np.cos(along)]])
        near = _ransac_circle(pts, strength, cx, cy, r0, turned @ np.diag([1 / stretch, 1.0]) @ turned.T)
        first = None if near is None else ellipse.sphere(near, lens)
        if (
            first is None
            or first[2] > 0.75 * sp.d_max
            or first[3] < 0.25 * sp.d_min
            or np.hypot(first[0] - cx, first[1] - cy) > r0
        ):
            return None
        return first

    def _support(
        self,
        patch: np.ndarray,
        fit: ellipse.Ellipse,
        hit: np.ndarray,
        strength: np.ndarray,
        peak: float,
        rms: float,
        residual: np.ndarray,
        mode: str,
    ) -> tuple[int, float]:
        """Rays in the image and the support for the fitted center, before the noise penalty."""
        h, w = patch.shape
        cx, cy, a, b, phi = fit
        rad = _polar(self._ang - phi, a, b).astype(np.float32)
        x, y = self._cos * rad, self._sin * rad
        inside = (cx + x >= 1) & (cx + x <= w - 2) & (cy + y >= 1) & (cy + y <= h - 2)
        n = int(inside.sum())
        # Probe just beyond the blurred edge (~3 px), close enough to catch a marker across it.
        step = min(0.1, 3.0 / b)
        profile = np.array([[0.60], [0.75], [1 - step], [1 + step], [1.40]], np.float32)
        front, body, inner, outer, back = cv2.remap(
            patch, cx + profile * x, cy + profile * y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE
        )
        if rms > _edge_scale(b) or np.median(np.maximum(front, body)[hit]) < BLACK:
            return n, 0.0
        if np.median(np.abs(front - back)[hit]) < peak and _ring(patch, fit, x, y, hit):
            return n, 0.0
        strong = hit & (strength >= HALO * peak)
        low = np.minimum(inner, outer)
        levels = low[strong]
        median = float(np.median(levels))
        dark = min(BLACK, median - self.spec.min_contrast / 2)
        hidden = inside & ~strong
        if hidden.any():
            hidden &= _hidden(body, inner, outer, strong, self.spec.min_contrast, dark)
            if mode == "acquire":
                hidden &= np.roll(hidden, 1) | np.roll(hidden, -1)
        polarity = np.sign(inner - outer)
        arc = inside & hit
        count = int(arc.sum())
        adjacent = arc & np.roll(arc, 1)
        paired = adjacent & (np.roll(polarity, 1) == polarity)
        # With k random hits of independent sign, the expected count of like-signed
        # neighbors is k(k-1)/(2(n-1)). Require an excess of three Poisson sigmas.
        chance = count * (count - 1) / (2 * max(1, n - 1))
        if count < 3 or paired.sum() < chance + 3 * np.sqrt(chance):
            return n, 0.0
        if mode == "acquire":
            seen = np.flatnonzero(((paired | np.roll(paired, -1)) & strong) | (hidden & ~hit))
        else:
            seen = np.flatnonzero(strong | hidden | (arc & (np.abs(inner - outer) >= self.spec.min_contrast)))
        hidden &= ~hit
        if not seen.size or np.diff(seen, append=seen[0] + len(hit)).max() * 2 * np.pi / len(hit) > GAP:
            return n, 0.0
        # Geometric mean of coverage and agreement on the exposed rim. With no cover this is count/n.
        support = count / np.sqrt(n * (n - hidden.sum()))
        # An isolated weak peak cannot pin down the center. A black edge could
        # be ordinary shading, so discount it only if it is also an outlier.
        clear = strong | paired | np.roll(paired, -1)
        if np.any(low[clear] < dark):
            sigma = 1.4826 * np.median(np.abs(levels - median))
            clear &= low >= min(dark, median - 3 * sigma)
        uncertainty = self._uncertainty(clear, count, adjacent, residual, rms, b, mode)
        return n, float(support / (1 + uncertainty**3))

    def _uncertainty(
        self,
        clear: np.ndarray,
        count: int,
        adjacent: np.ndarray,
        residual: np.ndarray,
        rms: float,
        b: float,
        mode: str,
    ) -> float:
        # Radial errors are approximately cos(t) dx + sin(t) dy + dr. Centering removes the unknown dr.
        # A uniform rim has count/2 information on each axis.
        normals = np.stack((self._cos[clear], self._sin[clear]))
        normals -= normals.mean(axis=1, keepdims=True)
        weakest = np.linalg.eigvalsh(normals @ normals.T)[0]
        if weakest <= 0:
            return float("inf")
        # Adjacent differences cancel smooth changes such as lens distortion. The variance
        # of an independent difference is twice that of a single measurement. Uneven
        # coverage makes even smooth changes matter for the center, so use the full
        # radial error for the excess variance along the weaker axis.
        diff = (residual - np.roll(residual, 1))[adjacent]
        jitter = (diff @ diff) / (2 * len(diff))
        inflation = count / (2 * weakest)
        spread = np.sqrt(jitter + rms**2 * max(0, inflation - 1))
        # A search needs a plausible shape. A track needs a precise center:
        # its standard error on a uniform rim is spread / sqrt(count / 2).
        scale = 0.6 * np.sqrt(count / 2) if mode == "track" else _edge_scale(b)
        # On a small oval the search itself can clip the ends and leave a round arc.
        # Two standard deviations of radial error should fit inside the search band.
        return float(max(spread / scale, 2 * rms * np.sqrt(inflation) / (RIM_BAND * b)))

    def _radial(
        self, grad: tuple[np.ndarray, np.ndarray], cx: float, cy: float, r: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        """The gradient along each ray from (cx, cy) at radii r (rays × samples): (its part along the ray, its size)."""
        xs = (cx + r * self._cos[:, None]).astype(np.float32)
        ys = (cy + r * self._sin[:, None]).astype(np.float32)
        gx, gy = (cv2.remap(g, xs, ys, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT) for g in grad)
        return gx * self._cos[:, None] + gy * self._sin[:, None], cv2.magnitude(gx, gy)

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
