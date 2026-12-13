"""A recorded Balance run read back: where the ball was on the plate, each push and how it came back, and (with camd's video of the
run) the video with those numbers on it.

    uv run python -m bench.ballrun TAPE [-o DIR] [--video BOARD_DIR] [--calib FILE] [--ball tennis]

TAPE: a tape file or a record name of this state dir. A push: the ball, having rested inside BALL_REST mm, goes past FAR mm; it is back when it
next rests inside BALL_REST. The video's frames are joined to the tape's by the one constant between camd's `mono` and the tape's `t_exp`."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

import numpy as np

from core import paths
from core.rig import rig_of
from host.base import tracking
from host.rules.applied import Applied
from host.served.runbundle import tape_file
from host.served.recvideo import camd_name
from host.tapes import tape
from host.tapes.runlog import RunLog
from hw.ball import BALLS
from hw.camera import Camera
from kin.crank import pose_rotation
from kin.tilt import lean

BALL_REST, FAR, HOLD = 20.0, 30.0, 0.3  # mm, mm, s (the ball's rest radius: REST is the crank's, rad/s, powerrules.py)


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
    """From sample i the ball stays inside BALL_REST for HOLD s (seen throughout, not a gap that hides it)."""
    j = int(np.searchsorted(t, t[i] + HOLD))
    return j < len(t) and j - i > 10 and bool(r[i:j].max() < BALL_REST) and t[j - 1] - t[i] > 0.8 * HOLD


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


def _tilt(pose: np.ndarray) -> np.ndarray:
    """The plate's tilt per row (deg): kin.tilt.lean, the one owner of it. A row without a pose stays NaN (lean alone would call it 0)."""
    return np.array([lean(p) if np.isfinite(p[3:5]).all() else np.nan for p in pose])


def summary(t: np.ndarray, xy: np.ndarray, pose: np.ndarray) -> dict:
    ok = np.isfinite(xy[:, 0])
    ts, r = t[ok] - t[0], np.hypot(*xy[ok].T)
    tilt = _tilt(pose)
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
    tilt = _tilt(pose)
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

    from vision.source import VideoSource  # lazy: cv2 (the video only)

    rows = [json.loads(x) for x in (video / "rows.jsonl").read_text().splitlines()]
    mono = np.array([x["mono"] for x in rows])
    offset = clock_offset(mono, t)
    cap = VideoSource(str(video / "video.avi"))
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
        grab = cap.read()
        if grab is None or grab.image is None:
            break
        img, ts = grab.image, m - offset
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


MISS_GAP = 1.0  # s: a missed frame is placed on the straight line between the sightings around it, when they are no further apart


def placed(t: np.ndarray, xy: np.ndarray) -> np.ndarray:
    """Every sample's position (mm, plate): the sighting's, or a missed one's interpolated across a gap of at most MISS_GAP (else NaN)."""
    ok = np.flatnonzero(np.isfinite(xy[:, 0]))
    out = xy.copy()
    if len(ok) < 2:
        return out
    j = np.clip(np.searchsorted(ok, np.arange(len(t))), 1, len(ok) - 1)
    fill = ~np.isfinite(xy[:, 0]) & (t > t[ok[0]]) & (t < t[ok[-1]]) & (t[ok[j]] - t[ok[j - 1]] <= MISS_GAP)
    for axis in (0, 1):
        out[fill, axis] = np.interp(t[fill], t[ok], xy[ok, axis])
    return out


def pooled(docs: list[dict[str, Any]]) -> dict[str, Any]:
    """Several runs' returns as one set."""
    each = [r for d in docs for r in d.get("returns", {}).get("each", [])]
    back = np.array([r["back_s"] for r in each if r["back_s"] is not None])
    peak = np.array([r["peak_mm"] for r in each if r["peak_mm"] is not None])
    spread = lambda a: {} if not len(a) else {"median": round(float(np.median(a)), 2), "p90": round(float(np.percentile(a, 90)), 2), "max": float(a.max())}
    return {
        "runs": len(docs),
        "returns": len(each),
        "recovered": len(back),
        "back_s": spread(back),
        "peak_mm": spread(peak),
        "seen_pct": [d["seen_pct"] for d in docs],
        "detector_jumps": sum(d["detector_jumps"] for d in docs),
    }


def miss_map(seen: list[tuple[np.ndarray, np.ndarray]], path: Path, radius_mm: float) -> None:
    """Where on the plate the detector misses: the share of frames without a sighting per 20 mm cell, from (placed positions, seen) of runs."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Circle

    from bench.plot_style import apply_common_style  # lazy: matplotlib (the plot only)

    apply_common_style()
    xy = np.concatenate([p for p, _ in seen])
    hit = np.concatenate([s for _, s in seen])
    ok = np.isfinite(xy[:, 0])
    edges = np.arange(-radius_mm, radius_mm + 20.0, 20.0)
    total = np.histogram2d(xy[ok, 0], xy[ok, 1], bins=(edges, edges))[0]
    missed = np.histogram2d(xy[ok & ~hit, 0], xy[ok & ~hit, 1], bins=(edges, edges))[0]
    share = np.where(total >= 20, missed / np.maximum(total, 1), np.nan)  # (under 20 frames: too few to say)
    fig = plt.figure(figsize=(5.4, 4.6))
    ax = fig.add_axes((0.17, 0.12, 0.66, 0.82))
    mesh = ax.pcolormesh(edges, edges, 100 * share.T, cmap="magma_r", vmin=0, vmax=100)
    ax.add_patch(Circle((0, 0), radius_mm, fill=False, color="0.3", lw=0.8))
    ax.set_aspect("equal")
    ax.set_xlabel("plate x (mm)")
    ax.set_ylabel("plate y (mm)")
    fig.colorbar(mesh, cax=fig.add_axes((0.85, 0.12, 0.03, 0.82)), label="frames without a sighting (%)")
    fig.savefig(path, dpi=200)
    plt.close(fig)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="bench.ballrun", description="Recorded Balance runs read back.")
    ap.add_argument("tape", nargs="+", help="tape files or record names; several are also pooled (all.json, misses.png)")
    ap.add_argument("-o", "--out", type=Path, help="write summary.json and the figure here (and the annotated video, when there is one)")
    ap.add_argument("--video", type=Path, help="camd's video of the run (default: <board dir>/<name> when it is there)")
    ap.add_argument("--calib", type=Path, default=paths.calibration_path())
    ap.add_argument("--ball", default="tennis", choices=list(BALLS))
    a = ap.parse_args(argv)
    docs, seen = [], []
    rig = rig_of()
    cam = Applied.load(a.calib).camera(Camera(rig))
    for name in a.tape:
        file = Path(name) if Path(name).exists() else tape_file(name)
        record = file.name.split(".")[0]
        run, document = RunLog.read_tape(file)
        keep = ball_frames(run, float(tape.run_meta(document.header)["camera"]["tau_s"]))
        t, xy, pose = ball_path(run, cam, np.asarray(rig["platform"]["center"], float), BALLS[a.ball].radius * 1000, keep)
        ok = np.isfinite(xy[:, 0])
        doc = {"tape": file.name, **summary(t, xy, pose)}
        if _targets(document.events):
            doc["returns"] = returns(document.events, float(t[0]), t[ok] - t[0], np.hypot(*xy[ok].T))
            marks = [(e["t"], e["fields"]["x"], e["fields"]["y"]) for e in _targets(document.events)]
            doc["steps"] = tracking.step_score(t[ok], xy[ok], marks)
        docs.append(doc)
        seen.append((placed(t, xy), ok))
        print(json.dumps(doc, indent=1))
        if a.out is None:
            continue
        out = a.out if len(a.tape) == 1 else a.out / record
        out.mkdir(parents=True, exist_ok=True)
        (out / "summary.json").write_text(json.dumps(doc, indent=1) + "\n")
        figure(t, xy, pose, doc, out / "distance.png")
        video = a.video or paths.board_dir() / camd_name(record)
        if (video / "video.avi").exists():
            annotate(video, t, xy, pose, [run.frame_px[i] for i in keep], out)
    if len(docs) < 2:
        return
    print(json.dumps(pooled(docs), indent=1))
    if a.out is not None:
        (a.out / "all.json").write_text(json.dumps(pooled(docs), indent=1) + "\n")
        miss_map(seen, a.out / "misses.png", float(rig["platform"]["radius"]))


if __name__ == "__main__":
    main()
