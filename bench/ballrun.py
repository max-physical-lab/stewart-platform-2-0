"""A recorded Balance run read back: where the ball was on the plate, each push and how it came back, and (with camd's video of the
run) the video with those numbers on it.

    uv run python -m bench.ballrun TAPE [-o DIR] [--video BOARD_DIR] [--calib FILE] [--ball tennis]

TAPE: a tape file or a record name of this state dir. A push: the ball, having rested inside REST mm, goes past FAR mm; it is back when it
next rests inside REST. The video's frames are joined to the tape's by the one constant between camd's `mono` and the tape's `t_exp`."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

import numpy as np

from core import paths
from core.rig import rig_of
from host.rules.applied import Applied
from host.served.realrecord import tape_path
from host.served.recvideo import camd_name
from host.tapes import tape
from host.tapes.runlog import RunLog
from hw.ball import BALLS
from hw.camera import Camera
from kin.crank import pose_rotation

REST, FAR, HOLD = 20.0, 30.0, 0.3  # mm, mm, s


def ball_frames(run: RunLog, tau: float) -> np.ndarray:
    """The indices of the ball head's frames. The tape also holds the board stream's empty detections (REAL, nothing to see while the
    camera runs its ball profile) in tapes made before #608 (since then cam_tap keeps none once the ball head is on): exactly those arrive `tau` after
    their exposure (host/served/realrecord.py cam_tap)."""
    late = run.frame_t - np.asarray(run.frame_truth_t, float)
    return np.array([i for i, px in enumerate(run.frame_px) if px is not None or abs(late[i] - tau) > 1e-5], int)


def ball_path(run: RunLog, cam: Camera, center: np.ndarray, radius_mm: float, keep: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Per ball frame `keep`: its exposure time, the ball's centre on the plate (mm, NaN: unseen) and the pose setpoint (mm, deg)."""
    t = np.asarray(run.frame_truth_t, float)[keep]
    pose = run.setpoint[np.minimum(np.searchsorted(run.tick_t, t), len(run.tick_t) - 1)]
    xy = np.full((len(t), 2), np.nan)
    for i, px in enumerate(run.frame_px[k] for k in keep):
        if px is not None:
            xy[i] = cam.backproject(np.asarray(px[0]), pose_rotation(*pose[i, 3:]), center + pose[i, :3], radius_mm)[:2]
    return t, xy, pose


def rests(t: np.ndarray, r: np.ndarray, i: int) -> bool:
    """From sample i the ball stays inside REST for HOLD s (seen throughout, not a gap that hides it)."""
    j = int(np.searchsorted(t, t[i] + HOLD))
    return j < len(t) and j - i > 10 and bool(r[i:j].max() < REST) and t[j - 1] - t[i] > 0.8 * HOLD


def pushes(t: np.ndarray, r: np.ndarray) -> list[tuple[int, int]]:
    """(first sample past FAR, sample it rests again) of each push, in the seen samples' t and distance r; the start's approach is none."""
    i = next((k for k in range(len(t)) if rests(t, r, k)), len(t))
    out: list[tuple[int, int]] = []
    while i < len(t):
        if r[i] <= FAR:
            i += 1
            continue
        k = i
        while k < len(t) - 1 and not rests(t, r, k):
            k += 1
        out.append((i, k))
        i = k + 1
    return out


def _targets(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The tape's log lines that moved the target (host/served/realtarget.py)."""
    return [e for e in events if e.get("type") == "log" and e.get("what") == "target"]


def returns(events: list[dict[str, Any]], t0: float, ts: np.ndarray, r: np.ndarray) -> dict[str, Any]:
    """Each time the target came back to the centre (the tape's `target` events: host.client --disturb): how far out the ball was, and how
    long until it rested there again (None: not before the next disturbance). In the seen samples' time ts (s from t0) and distance r."""
    moves = [(e["t"] - t0, math.hypot(e["fields"]["x"], e["fields"]["y"])) for e in _targets(events)]
    out = []
    for n, (when, radius) in enumerate(moves):
        if radius > 0:
            continue
        until = moves[n + 1][0] if n + 1 < len(moves) else math.inf
        a, b = int(np.searchsorted(ts, when)), int(np.searchsorted(ts, until))
        if a >= b:
            out.append({"t_s": round(when, 2), "start_mm": None, "peak_mm": None, "back_s": None})
            continue
        k = next((k for k in range(a, b) if rests(ts[:b], r[:b], k)), None)
        peak = float(r[a : b if k is None else k + 1].max())
        out.append(
            {"t_s": round(when, 2), "start_mm": round(float(r[a])), "peak_mm": round(peak), "back_s": None if k is None else round(float(ts[k]) - when, 2)}
        )
    back = [x["back_s"] for x in out if x["back_s"] is not None]
    return {
        "n": len(out),
        "recovered": len(back),
        "back_s_median": round(float(np.median(back)), 2) if back else None,
        "back_s_max": max(back, default=None),
        "each": out,
    }


def summary(t: np.ndarray, xy: np.ndarray, pose: np.ndarray) -> dict:
    ok = np.isfinite(xy[:, 0])
    ts, r = t[ok] - t[0], np.hypot(*xy[ok].T)
    tilt = np.degrees(np.arccos(np.cos(np.radians(pose[:, 3])) * np.cos(np.radians(pose[:, 4]))))
    start = next((float(ts[k]) for k in range(len(ts)) if rests(ts, r, k)), None)
    ev = pushes(ts, r)
    begins = ([] if start is None else [int(np.searchsorted(ts, start))]) + [k for _, k in ev]
    quiet = list(zip(begins, [*(i for i, _ in ev), len(ts)], strict=False))  # (never settled: none)
    a, b = max(quiet, key=lambda ab: ts[ab[1] - 1] - ts[ab[0]], default=(0, 0))
    a = int(np.searchsorted(ts, ts[a] + 1.0))  # (its first second still settles)
    out = []
    for i, k in ev:
        w = (t - t[0] >= ts[i]) & (t - t[0] <= ts[k])
        out.append(
            {
                "t_s": round(float(ts[i]), 2),
                "peak_mm": round(float(r[i : k + 1].max())),
                "back_s": round(float(ts[k] - ts[i]), 2),
                "max_tilt_deg": round(float(tilt[w].max()), 1),
            }
        )
    return {
        "secs": round(float(t[-1] - t[0]), 2),
        "seen_pct": round(float(ok.mean()) * 100, 1),
        "start_r_mm": round(float(r[0])),
        "centred_after_s": None if start is None else round(start, 2),
        "quiet": {}
        if b <= a
        else {
            "from_s": round(float(ts[a]), 2),
            "to_s": round(float(ts[b - 1]), 2),
            "median_mm": round(float(np.median(r[a:b])), 1),
            "max_mm": round(float(r[a:b].max()), 1),
        },
        "max_tilt_deg": round(float(tilt.max()), 2),
        "detector_jumps": int(((np.diff(ts) < 0.03) & (np.hypot(*np.diff(xy[ok], axis=0).T) > 30.0)).sum()),  # (30 mm a frame: no ball)
        "pushes": out,
    }


def figure(t: np.ndarray, xy: np.ndarray, pose: np.ndarray, doc: dict, path: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from bench.plot_style import apply_common_style  # lazy: matplotlib (the plot only)

    apply_common_style()
    ts, r = t - t[0], np.hypot(xy[:, 0], xy[:, 1])
    fig = plt.figure(figsize=(10.0, 4.35))
    ax = fig.add_axes((0.08, 0.18, 0.84, 0.72))
    ax.plot(ts, r, color="#1f4e79", lw=1.4, label="ball distance from target")
    for n, p in enumerate(doc["pushes"], 1):
        ax.annotate(f"{n}", (p["t_s"] + 0.3, min(p["peak_mm"] + 6, 150)), ha="center", fontsize=10)
    for back in doc.get("returns", {}).get("each", []):  # (dotted: the target back at the centre)
        ax.axvline(back["t_s"], color="0.45", lw=0.7, ls=":")
    ax.set_xlim(0, ts[-1])
    ax.set_ylim(0, 160)
    ax.set_xlabel("time (s)")
    ax.set_ylabel("distance (mm)")
    tilt = np.degrees(np.arccos(np.cos(np.radians(pose[:, 3])) * np.cos(np.radians(pose[:, 4]))))
    bx = ax.twinx()
    bx.plot(ts, tilt, color="#c0504d", lw=0.8, alpha=0.6, label="plate tilt")
    bx.set_ylim(0, 2.6 * max(12.0, float(tilt.max())))
    bx.set_ylabel("tilt (deg)")
    (h1, l1), (h2, l2) = ax.get_legend_handles_labels(), bx.get_legend_handles_labels()
    ax.legend([*h1, *h2], [*l1, *l2], loc="upper left", frameon=False, fontsize=10)
    fig.savefig(path, dpi=300)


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

    rows = [json.loads(x) for x in (video / "rows.jsonl").read_text().splitlines()]
    mono = np.array([x["mono"] for x in rows])
    offset = clock_offset(mono, t)
    cap = cv2.VideoCapture(str(video / "video.avi"))
    fps = float(round((len(rows) - 1) / max(mono[-1] - mono[0], 1e-3)))  # (nominal: a frame's time is on it; MPEG-4 takes no fine rate)
    writer = cv2.VideoWriter(str(out / "annotated.mp4"), cv2.VideoWriter.fourcc(*"mp4v"), fps, (640, 480))
    sheet: list[np.ndarray] = []
    sheets, next_at = 0, -1e9

    def flush() -> None:
        nonlocal sheets
        sheet.extend([np.zeros_like(sheet[0])] * (-len(sheet) % 6))
        cv2.imwrite(str(out / f"sheet-{sheets:02d}.jpg"), np.vstack([np.hstack(sheet[i : i + 6]) for i in range(0, len(sheet), 6)]))
        sheets += 1
        sheet.clear()

    for m in mono:
        ok, img = cap.read()
        if not ok:
            break
        ts = m - offset
        i = int(np.argmin(np.abs(t - ts)))
        label = f"{ts - t[0]:7.3f}s"
        if abs(t[i] - ts) < 0.012:
            label += f" r{pose[i, 3]:+.1f} p{pose[i, 4]:+.1f}" + (f" ball {xy[i, 0]:4.0f} {xy[i, 1]:4.0f}" if np.isfinite(xy[i, 0]) else " ball -")
            if (px := pixels[i]) is not None:
                cv2.drawMarker(img, (int(px[0][0] / 2), int(px[0][1] / 2)), (0, 255, 0), cv2.MARKER_CROSS, 18, 2)  # (the video is half size)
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


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="bench.ballrun", description="A recorded Balance run read back.")
    ap.add_argument("tape", help="a tape file or a record name")
    ap.add_argument("-o", "--out", type=Path, help="write summary.json and the figure here (and the annotated video, when there is one)")
    ap.add_argument("--video", type=Path, help="camd's video of the run (default: <board dir>/<name> when it is there)")
    ap.add_argument("--calib", type=Path, default=paths.calibration_path())
    ap.add_argument("--ball", default="tennis", choices=list(BALLS))
    a = ap.parse_args(argv)
    file = Path(a.tape) if Path(a.tape).exists() else tape_path(a.tape)
    run, document = RunLog.read_tape(file)
    rig = rig_of()
    keep = ball_frames(run, float(tape.run_meta(document.header)["camera"]["tau_s"]))
    cam = Applied.load(a.calib).camera(Camera(rig))
    t, xy, pose = ball_path(run, cam, np.asarray(rig["platform"]["center"], float), BALLS[a.ball].radius * 1000, keep)
    doc = {"tape": file.name, **summary(t, xy, pose)}
    ok = np.isfinite(xy[:, 0])
    if _targets(document.events):
        doc["returns"] = returns(document.events, float(t[0]), t[ok] - t[0], np.hypot(*xy[ok].T))
    print(json.dumps(doc, indent=1))
    if a.out is None:
        return
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "summary.json").write_text(json.dumps(doc, indent=1) + "\n")
    figure(t, xy, pose, doc, a.out / "distance.png")
    video = a.video or paths.board_dir() / camd_name(file.name.split(".")[0])
    if (video / "video.avi").exists():
        annotate(video, t, xy, pose, [run.frame_px[i] for i in keep], a.out)


if __name__ == "__main__":
    main()
