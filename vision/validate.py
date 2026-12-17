"""The detector against the camera model's truth, without hardware (docs/hardware/camera.md "Vision").

    uv run python -m vision.validate [--quick] [--md] [--out FILE JSON]

Frames are drawn from the sim camera model (vision/synth.py) for a ball of known radius at known 3-D points, run through
`Detector`, and judged against `Camera.project` / `Camera.diameter`: the pixel and apparent diameter the filters assume
(`px` the center's projection, `d_px` the outline's minor axis). Tables, each row an
imaging condition: miss rate (no detection), outliers (a pixel error over 3 px), the pixel error's bias (mean) and rms per
axis, the same for d_px, and the rms against the pixel noise the filters assume (the retired flight filter's FlightSpec: 0.6 px for
both; plant/sensor.py CameraSpec's sim camera: 0.3 px, 0.5 px). The bias is separated from the scatter because a
filter treats a bias as a calibration error (≤ 1–2 px, docs/bringup.md §4), not as noise.
"""

from __future__ import annotations

import argparse
import json
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np

from hw.ball import BALLS
from hw.camera import Camera
from kin.crank import pose_rotation

from . import markers, synth
from .detect import Detector, DetectorSpec
from .score import is_hit
from core.rig import rig_of

ASSUMED_PX = 0.6  # what a filter takes as the detector's noise
OUTLIER_PX = 3  # a pixel error over this is an outlier (the table's column)


def camera() -> Camera:
    return Camera(rig_of())


@dataclass
class Case:
    """One frame to draw: a ball at plate-frame (x, y) mm, `h` mm above the plate's top, the plate at `pose`."""

    xy: tuple[float, float]
    h: float
    pose: tuple = (0, 0, 0, 0, 0, 0)  # mm, deg (host convention): x, y, z, roll, pitch, yaw
    vel: tuple = (0.0, 0.0, 0.0)  # mm/s world


@dataclass
class Result:
    n: int = 0
    miss: int = 0
    wrong: int = 0
    e: list = field(default_factory=list)  # (du, dv, dd, conf) of the detected
    ms: list = field(default_factory=list)  # CPU ms of each detect


def scene(cam: Camera, c: Case) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(R, plate origin mm, ball center world mm)."""
    R = pose_rotation(*c.pose[3:])
    x = cam.center + np.asarray(c.pose[:3], float)
    return R, x, x + R @ np.array([c.xy[0], c.xy[1], cam.plate_top + c.h])


def evaluate(
    cam: Camera,
    cases: list[Case],
    im: synth.Imaging,
    spec: DetectorSpec,
    radius: float = 20.0,
    seeds: int = 2,
    decoys: bool = False,
    track: bool = False,
) -> Result:
    """Each case drawn `seeds` times with fresh noise. `track`: detected from a prior 2 px / 3 % off the truth."""
    det = Detector(spec, cam.f, (cam.cx, cam.cy))
    out = Result()
    rng = np.random.default_rng(7)
    for c in cases:
        R, x, ball = scene(cam, c)
        px, d = synth.truth(cam, R, ball, radius)
        if not (cam.in_image(px) and d / 2 < min(px[0], px[1], cam.w - px[0], cam.h - px[1])):
            continue
        dec = markers.decoys(cam, R, x) if decoys else None
        for _ in range(seeds):
            img = synth.render(cam, R, x, ball, radius, im, rng, np.asarray(c.vel, float))
            prior = (px[0] + 1.4, px[1] - 1.4, d * 1.03) if track else None
            t0 = time.process_time()
            r = det.detect(img, prior, dec)
            out.ms.append((time.process_time() - t0) * 1e3)
            out.n += 1
            if r is None:
                out.miss += 1
            elif not is_hit(np.hypot(*(r.px - px)), OUTLIER_PX):
                out.wrong += 1
            else:
                out.e.append((*(r.px - px), r.d_px - d, r.conf))
    return out


def row(label: str, r: Result) -> str:
    e = np.array(r.e) if r.e else np.full((1, 4), np.nan)
    bu, bv, bd = e[:, :3].mean(0)
    su, sv, sd = e[:, :3].std(0)
    rms = float(np.sqrt((su**2 + sv**2) / 2))
    return (
        f"| {label} | {r.n} | {100 * r.miss / max(r.n, 1):.0f} % | {100 * r.wrong / max(r.n, 1):.0f} % | "
        f"{bu:+.2f} / {bv:+.2f} | {rms:.2f} | {bd:+.2f} | {sd:.2f} | {rms / ASSUMED_PX:.2f} | "
        f"{e[:, 3].mean():.2f} | {np.mean(r.ms):.1f} |"
    )


HEAD = "| {} | frames | miss | outlier | px bias u / v | px rms | d bias | d rms | px rms / 0.6 | conf | CPU ms |\n|---|---|---|---|---|---|---|---|---|---|---|"


def grid(heights, span=80.0, k=3, pose=(0, 0, 0, 0, 0, 0), vel=(0.0, 0.0, 0.0)) -> list[Case]:
    g = np.linspace(-span, span, k)
    return [Case((float(a), float(b)), h, pose, vel) for h in heights for a in g for b in g]


def tables(cam: Camera, quick: bool) -> dict[str, list[tuple[str, Result]]]:
    base, spec, seeds = synth.Imaging(), DetectorSpec(), 1 if quick else 2
    k = 2 if quick else 3
    out: dict[str, list[tuple[str, Result]]] = {}
    hs = (20, 100, 300, 800, 1500)
    out["height above the plate (3×3 positions over ±80 mm, default imaging)"] = [
        (f"{h} mm", evaluate(cam, grid([h], k=k), base, spec, seeds=seeds)) for h in hs
    ]
    mid = grid([30, 300, 1000], span=60, k=2)
    out["read noise (gray levels rms of 255; shot noise 0.5·level on top)"] = [
        (f"{s:g}", evaluate(cam, mid, replace(base, read_noise=s), spec, seeds=seeds)) for s in (1, 2, 4, 8, 16)
    ]
    out["lens blur (PSF sigma px)"] = [
        (f"{s:g}", evaluate(cam, mid, replace(base, blur_px=s), spec, seeds=seeds)) for s in (0.4, 0.7, 1.0, 1.5, 2.5)
    ]
    out[
        "motion blur (the ball moves L px over the exposure: L = v·exposure·f/distance; 300 mm above the plate, 2 ms)"
    ] = [
        (
            f"L = {b:g} px (v = {b * 0.281:.2f} m/s)",
            evaluate(cam, grid([300], span=60, k=3, vel=(b * 281.0, 0, 0)), base, spec, seeds=seeds),
        )
        for b in (0, 2, 4, 8, 16)
    ]
    out["ball size (radius mm: ping-pong 20, golf 21.3, tennis 33.5), 3×3 at 150 mm"] = [
        (name, evaluate(cam, grid([150], k=k), base, spec, radius=b.radius_mm, seeds=seeds))
        for name, b in BALLS.items()
    ]
    tilt = [
        Case((float(a), float(b)), h, (0, 0, 7, 6.0, -5.0, 10.0))
        for h in (30, 300)
        for a in (-60, 0, 60)
        for b in (-60, 60)
    ]
    out["plate tilted (6°, −5°, yaw 10°, z +7)"] = [("tilted", evaluate(cam, tilt, base, spec, seeds=seeds))]
    on = [Case((float(a), float(b)), 20.0) for a in (-80, -40, 0, 40, 80) for b in (-40, 0, 40)]
    out["ball over a printed marker (centered on it, 20 mm above the plate)"] = [
        ("bright", evaluate(cam, on, base, spec, seeds=seeds)),
        (
            "dark + decoys",
            evaluate(cam, on, replace(base, polarity="dark"), replace(spec, polarity="dark"), seeds=seeds, decoys=True),
        ),
    ]
    out["acquire vs track (prior 2 px off), default imaging, 3×3 at 100 and 800 mm"] = [
        (name, evaluate(cam, grid([100, 800], k=k), base, spec, seeds=seeds, track=t))
        for name, t in (("acquire", False), ("track", True))
    ]
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    cam = camera()
    res = tables(cam, a.quick)
    for title, rows in res.items():
        print(f"\n**{title}**\n\n" + HEAD.format("") + "\n" + "\n".join(row(lab, r) for lab, r in rows))
    if a.out:
        a.out.write_text(
            json.dumps(
                {
                    t: {lab: {"n": r.n, "miss": r.miss, "wrong": r.wrong, "e": r.e} for lab, r in rows}
                    for t, rows in res.items()
                }
            )
        )


if __name__ == "__main__":
    main()
