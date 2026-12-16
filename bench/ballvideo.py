"""A tape's clock against camd's video, and the annotated video of a run (annotated.mp4 and sheet-NN.jpg): bench/ballrun.py writes them beside its figures."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np


def clock_offset(mono: np.ndarray, t: np.ndarray) -> float:
    """camd's `mono` minus the tape's `t_exp`: the one difference nearly every frame shares; ValueError when the two are not one run."""
    d = (mono[None, :] - t[:: max(1, len(t) // 400), None]).ravel()
    u, n = np.unique(np.round(d / 1e-4).astype(np.int64), return_counts=True)
    o = float(u[n.argmax()]) * 1e-4
    near = mono[np.abs(mono[None, :] - (t[:, None] + o)).argmin(1)] - t - o
    o += float(np.median(near[np.abs(near) < 2e-3]))
    share = float(np.mean(np.abs(mono[None, :] - (t[:, None] + o)).min(1) < 1e-3))
    if share < 0.9:
        raise ValueError(f"the video is not this tape's: only {share:.0%} of its frames match")
    return o


def annotate(video: Path, t: np.ndarray, xy: np.ndarray, pose: np.ndarray, pixels: list, out: Path) -> None:
    """annotated.mp4 (each video frame with its time, the ball on the plate and the tilt) and sheet-NN.jpg (a frame every 0.5 s)."""
    import cv2

    from vision.source import VideoSource  # lazy: cv2 (the video only)

    rows = [json.loads(x) for x in (video / "rows.jsonl").read_text().splitlines()]
    mono = np.array([x["mono"] for x in rows])
    offset = clock_offset(mono, t)
    cap = VideoSource(str(video / "video.avi"))
    fps = float(
        round((len(rows) - 1) / max(mono[-1] - mono[0], 1e-3))
    )  # (nominal: a frame's time is on it; MPEG-4 takes no fine rate)
    writer = cv2.VideoWriter(str(out / "annotated.mp4"), cv2.VideoWriter.fourcc(*"mp4v"), fps, (640, 480))
    sheet: list[np.ndarray] = []
    sheets, next_at = 0, -1e9

    def flush() -> None:
        nonlocal sheets
        sheet.extend([np.zeros_like(sheet[0])] * (-len(sheet) % 6))
        cv2.imwrite(
            str(out / f"sheet-{sheets:02d}.jpg"),
            np.vstack([np.hstack(sheet[i : i + 6]) for i in range(0, len(sheet), 6)]),
        )
        sheets += 1
        sheet.clear()

    for m in mono:
        grab = cap.read()
        if grab is None or grab.image is None:
            break
        img, ts = grab.image, m - offset
        i = int(np.argmin(np.abs(t - ts)))
        label = f"{ts - t[0]:7.3f}s"
        if abs(t[i] - ts) < 0.012:
            label += f" r{pose[i, 3]:+.1f} p{pose[i, 4]:+.1f}" + (
                f" ball {xy[i, 0]:4.0f} {xy[i, 1]:4.0f}" if np.isfinite(xy[i, 0]) else " ball -"
            )
            if (px := pixels[i]) is not None:
                cv2.drawMarker(
                    img, (int(px[0][0] / 2), int(px[0][1] / 2)), (0, 255, 0), cv2.MARKER_CROSS, 18, 2
                )  # (the video is half size)
        cv2.rectangle(img, (0, 0), (640, 26), (0, 0, 0), -1)
        cv2.putText(img, label, (6, 19), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 1)
        writer.write(img)
        if ts >= next_at:
            sheet.append(cv2.resize(img, (320, 240), interpolation=cv2.INTER_AREA))
            next_at = ts + 0.5
            if len(sheet) == 36:
                flush()
    if sheet:
        flush()
    writer.release()
