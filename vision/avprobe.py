"""The camera-format probe for #550: what each capture path costs on this Mac, and whether its frames are the same picture.

    uv run --frozen --with pyobjc-framework-avfoundation --with pyobjc-framework-coremedia --with pyobjc-framework-quartz \
        --with pyobjc-framework-libdispatch python -m vision.avprobe [--formats cv2,bgra,2vuy,yuvs,420v,420f] [--seconds 10] [--fps 120]

`--selftest` first (no camera: the gray of each format on CoreVideo's own buffers).

Run it on felix, **from Terminal.app** (the process a person allowed the camera to; an ssh shell is refused), with camd **stopped** and the
board still, in a REAL-free window (camd owns the camera; the probe opens it itself, one path after another, closing each).

Per path, two phases of `--seconds` each: IDLE (no frame is decoded: what camd costs with nothing to detect, the #550 number) and
WANTED (a frame decoded to gray 15 times a second, a watched head's rate). Each reports frames/s, the process's CPU in cores (all its
threads, the capture graph's included: `time.process_time`, as `ps` shows camd), and in WANTED the mean of its gray frames. After the last
path every one's mean image is compared with the first path's (`cv2`, camd's today): mean and 99th-percentile absolute gray difference,
which for a still scene is the format's own bias plus noise. `offset_ms` is the AvSource sample buffers' (arrival - presentation stamp):
the capture-to-callback delay the stamp would give (not used by camd). One JSON line per path, then a summary table. Nothing is written."""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable

import cv2
import numpy as np

from . import camowner
from .avsource import FORMATS, AvSource, frameworks
from .source import CameraError, Source, UsbSource

WANTED_HZ = 15.0  # frames decoded a second in the WANTED phase (camd's MAX_FPS)
SETTLE_S = 1.0  # s after an open before measuring (the camera's first frames, auto exposure)
PAUSE_S = 1.5  # s between two paths: the device is released


def first_camera(make: Callable[[int], Source], tries: int = 4) -> Source:
    """The first index whose camera opens (camd's rule: the one that gives 1280 x 960)."""
    errs = []
    for i in range(tries):
        try:
            return make(i)
        except CameraError as e:
            errs.append(f"{i}: {e}")
    raise CameraError("no camera: " + "; ".join(errs))


def maker(path: str, fps: float) -> Callable[[int], Source]:
    if path == "cv2":
        return lambda i: UsbSource(i, fps=fps)
    return lambda i: AvSource(i, fps=fps, pixel_format=path)


def phase(src: Source, seconds: float, wanted: bool) -> dict:
    """Read for `seconds`: frames, frames/s, cores of CPU, and (wanted) the sum of the gray frames decoded."""
    due, n, got, acc = 0.0, 0, 0, None
    cpu0, t0 = time.process_time(), time.monotonic()
    while (now := time.monotonic()) - t0 < seconds:
        take = wanted and now >= due
        g = src.read(lambda take=take: take)
        if g is None:
            raise CameraError("the source closed")
        n += 1
        if g.image is not None:
            due, got = now + 1.0 / WANTED_HZ, got + 1
            gray = (
                g.image if g.image.ndim == 2 else cv2.cvtColor(g.image, cv2.COLOR_BGR2GRAY)
            )  # (cv2 gives BGR; camd converts it the same way)
            acc = gray.astype(np.float64) if acc is None else acc + gray
    wall = time.monotonic() - t0
    return {
        "frames": n,
        "fps": round(n / wall, 1),
        "cores": round((time.process_time() - cpu0) / wall, 3),
        "decoded": got,
        "_sum": acc,
    }


def compare(ref: np.ndarray, other: np.ndarray) -> dict:
    """How far two mean gray images are apart (gray levels)."""
    if ref.shape != other.shape:
        return {"error": f"size {other.shape} against {ref.shape}"}
    d = np.abs(ref - other)
    return {
        "mean_abs": round(float(d.mean()), 3),
        "p99_abs": round(float(np.percentile(d, 99)), 3),
        "bias": round(float((other - ref).mean()), 3),
    }


def against_first(row: dict) -> str:
    """The table's three comparison cells: the numbers, `-` for the reference itself (or a path that decoded nothing), or why none were had."""
    v = row.get("vs_first")
    if v is None:
        return f"{'-':>9} {'-':>8} {'-':>6}"
    return v["error"] if "error" in v else f"{v['mean_abs']:9.3f} {v['p99_abs']:8.3f} {v['bias']:6.3f}"


def probe(path: str, seconds: float, fps: float) -> tuple[dict, np.ndarray | None]:
    t0 = time.monotonic()
    src = first_camera(maker(path, fps))
    try:
        opened = time.monotonic() - t0
        time.sleep(SETTLE_S)
        idle = phase(src, seconds, wanted=False)
        wanted = phase(src, seconds, wanted=True)
        offset = src.presentation_offset() if isinstance(src, AvSource) else None
        mean = None if wanted["_sum"] is None else wanted.pop("_sum") / max(wanted["decoded"], 1)
        idle.pop("_sum")
        wanted.pop("_sum", None)
        info = {k: src.info.get(k) for k in ("size", "fourcc", "capture")}
        row = {"path": path, "open_s": round(opened, 2), "idle": idle, "wanted": wanted, "info": info}
        row["offset_ms"] = None if offset is None else round(offset * 1e3, 2)
        return row, mean
    finally:
        src.close()


def selftest() -> None:
    """The gray each format gives from real CVPixelBuffers (CoreVideo's own stride and plane layout), no camera: an AssertionError says which."""
    fw = frameworks()
    coremedia, quartz = fw[1], fw[2]
    w, h = 64, 48
    luma = np.random.default_rng(550).integers(16, 236, (h, w), dtype=np.uint8)
    stretched = np.clip(np.round((luma.astype(float) - 16) * 255 / 219), 0, 255).astype(np.uint8)
    for name, fmt in FORMATS.items():
        err, buf = quartz.CVPixelBufferCreate(None, w, h, fmt.code, None, None)
        assert err == 0, f"{name}: no buffer"
        quartz.CVPixelBufferLockBaseAddress(buf, 0)
        if fmt.planes == 1:
            stride = quartz.CVPixelBufferGetBytesPerRow(buf)
            plane = np.frombuffer(quartz.CVPixelBufferGetBaseAddress(buf).as_buffer(stride * h), np.uint8).reshape(
                h, stride
            )
        else:
            stride = quartz.CVPixelBufferGetBytesPerRowOfPlane(buf, 0)
            plane = np.frombuffer(
                quartz.CVPixelBufferGetBaseAddressOfPlane(buf, 0).as_buffer(stride * h), np.uint8
            ).reshape(h, stride)
        if name == "bgra":
            plane[:, : 4 * w].reshape(h, w, 4)[..., :] = np.stack([luma] * 3 + [np.full_like(luma, 255)], axis=-1)
        elif name == "2vuy":
            plane[:, 1 : 2 * w : 2] = luma
        elif name == "yuvs":
            plane[:, 0 : 2 * w : 2] = luma
        else:
            plane[:, :w] = luma
        quartz.CVPixelBufferUnlockBaseAddress(buf, 0)
        src = AvSource.__new__(AvSource)
        src.fmt, src.name, src.cm, src.q = fmt, name, coremedia, quartz
        expect = luma if fmt.full_range else stretched
        assert np.array_equal(src.gray_of_buffer(buf), expect), f"{name}: the gray is not the luma"
        print(f"selftest {name}: ok (stride {stride})")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument(
        "--formats",
        default="cv2," + ",".join(FORMATS),
        help="the paths, in order; the first is the reference (cv2: OpenCV, camd's today)",
    )
    ap.add_argument("--seconds", type=float, default=10.0)
    ap.add_argument(
        "--selftest",
        action="store_true",
        help="only check the gray of each format on CoreVideo's own buffers (no camera; run it first)",
    )
    ap.add_argument("--fps", type=float, default=120.0, help="the ball profile's rate")
    a = ap.parse_args(argv)
    if sys.platform != "darwin":
        print("avprobe measures AVFoundation: macOS only", file=sys.stderr)
        return 2
    if a.selftest:
        selftest()
        return 0
    camowner.refuse_if_owned("avprobe", "stop camd first (a REAL-free window): the probe opens the camera itself")
    paths = a.formats.split(",")
    rows, ref = [], None
    for k, path in enumerate(paths):
        try:
            row, mean = probe(path, a.seconds, a.fps)
        except (
            CameraError,
            ValueError,
        ) as e:  # ValueError: PyObjC's NSInvalidArgumentException; one path's refusal must not end the others
            row, mean = {"path": path, "error": str(e)}, None
        if mean is not None and ref is None:
            ref = mean
        elif mean is not None and ref is not None:
            row["vs_first"] = compare(ref, mean)
        rows.append(row)
        print(json.dumps(row), flush=True)
        if k < len(paths) - 1:
            time.sleep(PAUSE_S)
    print(
        f"\n{'path':6} {'idle fps':>9} {'idle cores':>11} {'wanted cores':>13} {'mean abs':>9} {'p99 abs':>8} {'bias':>6} {'open s':>7}"
    )
    for r in rows:
        if "error" in r:
            print(f"{r['path']:6} ERROR {r['error']}")
            continue
        print(
            f"{r['path']:6} {r['idle']['fps']:9.1f} {r['idle']['cores']:11.3f} {r['wanted']['cores']:13.3f} {against_first(r)} {r['open_s']:7.2f}"
        )
    return 0 if all("error" not in r for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
