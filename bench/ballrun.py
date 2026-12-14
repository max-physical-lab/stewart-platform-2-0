"""A recorded Balance run read back: how far the ball was from its target, each goal step, each push and how it came back, what was pushed
from outside, where the host stalled, and (with camd's video of the run) the video with those numbers on it.

    uv run python -m bench.ballrun TAPE... [-o DIR] [--video BOARD_DIR] [--rig FILE] [--calib FILE] [--ball tennis]
    SP2_STATE_DIR=~/sp2-state uv run python -m bench.ballrun 'bal-12131839-*' -o DIR     # a whole session, in one call

TAPE: a tape file, a record name of this state dir, or a pattern of record names. Distances are from the target in force (the centre until the
tape's first `target` line). A push: the ball, having rested inside BALL_REST mm of it, goes past FAR mm with no target move between; it is back
when it next rests inside BALL_REST. Outside force: the ball's velocity changed by more than the plate's tilt and motion could (`outside_force`).
Stalls and faults come from the link log of the hub that ran the tape. Figures: bench/ballplots.py. The video's frames are joined to the tape's
by the one constant between camd's `mono` and the tape's `t_exp`."""

from __future__ import annotations

import argparse
import functools
import json
import math
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np

from bench import ballplots, inputs
from core import paths
from core.units import G_M
from host.base import tracking
from host.served.recvideo import camd_name
from host.tapes import tape
from host.tapes.runlog import RunLog
from hw.ball import BALLS
from hw.camera import Camera
from kin.crank import pose_rotation
from kin.tilt import lean

BALL_REST, FAR, HOLD = 20.0, 30.0, 0.3  # mm, mm, s (the ball's rest radius: REST is the crank's, rad/s, powerrules.py)
KICK, KICK_S, RIM_S = 0.05, 0.15, 1.0  # m/s past what the plate could give, s of the line each side, s not counted after the rim
ROLL = 5 / 7 * G_M  # m/s2 per sin(tilt): the most a rolling ball gets (a solid one; a tennis ball gets 3/5 g)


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


def goals_at(t: np.ndarray, marks: list[tuple[float, float, float]]) -> np.ndarray:
    """The target in force at each t (mm, plate): the centre until the first of `marks` [(t, x, y)]."""
    goals = np.array([(0.0, 0.0), *((x, y) for _, x, y in marks)])
    return goals[np.searchsorted([m[0] for m in marks], t, side="right")]


def between(ts: np.ndarray, cuts: list[float]) -> list[tuple[int, int]]:
    """The index ranges of `ts` between the target moves at `cuts`."""
    edges = [0, *(int(np.searchsorted(ts, c)) for c in cuts), len(ts)]
    return [(a, b) for a, b in zip(edges, edges[1:], strict=False) if b > a]


def _slopes(x: np.ndarray, y: np.ndarray, lo: np.ndarray, hi: np.ndarray) -> np.ndarray:
    """The least-squares slope of each column of `y` over `x` within each [lo, hi): by running sums."""

    def span(v: np.ndarray) -> np.ndarray:
        run = np.concatenate([np.zeros((1, *v.shape[1:])), np.cumsum(v, axis=0)])
        return run[hi] - run[lo]

    n, sx = (hi - lo)[:, None], span(x)[:, None]
    return (n * span(x[:, None] * y) - sx * span(y)) / (n * span(x * x)[:, None] - sx * sx)


def outside_force(t: np.ndarray, xy: np.ndarray, pose: np.ndarray, reach_mm: float = math.inf) -> np.ndarray:
    """The times the ball's velocity changed by more than the plate could have changed it: the line fitted to the KICK_S before an instant against
    the one after it (a detector's few-mm step at one instant is no slope), past what the last 0.2 s' tilt and the plate's own motion give in that
    time, and KICK. Past `reach_mm` from the centre it hits the rim: those, and the RIM_S after, are not counted. A detector jump (30 mm in a
    frame) is no force."""
    ok = np.isfinite(xy[:, 0]) & np.isfinite(pose[:, 0])
    t, p, q = t[ok], xy[ok] / 1000.0, pose[ok]
    if len(t) < 10:
        return np.empty(0)
    x, tilt, plate = t - t[0], _tilt(q), q[:, :2] / 1000.0
    a, b, i = np.searchsorted(t, t - KICK_S), np.searchsorted(t, t + KICK_S, side="right"), np.arange(len(t))
    jumps = np.r_[0, np.cumsum((np.diff(t) < 0.03) & (np.linalg.norm(np.diff(p, axis=0), axis=1) > 0.03))]
    i = i[(i - a >= 4) & (b - i >= 5) & (x - x[a] >= 0.6 * KICK_S) & (x[b - 1] - x >= 0.6 * KICK_S) & (jumps[b - 1] == jumps[a])]
    a, b, run = a[i], b[i], np.r_[0.0, np.cumsum(x)]
    dt = (run[b] - run[i]) / (b - i) - (run[i + 1] - run[a]) / (i + 1 - a)  # (from the one window's mean time to the other's)
    steep = np.array([tilt[s:e].max() for s, e in zip(np.searchsorted(t, t[i] - 0.2), b, strict=True)])
    cap = ROLL * np.sin(np.radians(steep)) * dt + np.linalg.norm(_slopes(x, plate, i, b) - _slopes(x, plate, a, i + 1), axis=1)
    hit = np.linalg.norm(_slopes(x, p, i, b) - _slopes(x, p, a, i + 1), axis=1) > cap + KICK
    at = t[i][hit]
    rim = np.hypot(*(p[i][hit] * 1000.0).T) > reach_mm
    return at[at - np.maximum.accumulate(np.where(rim, at, -np.inf)) >= RIM_S]


def episodes(times: np.ndarray, gap: float = 0.3) -> list[float]:
    """The first time of each run of `times` closer than `gap`."""
    return [round(float(x), 2) for i, x in enumerate(times) if i == 0 or x - times[i - 1] > gap]


@functools.lru_cache(maxsize=None)
def _link_log(path: Path) -> list[dict[str, Any]]:
    out = []
    for line in path.read_text(errors="replace").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:  # (the last line of a log being written)
            continue
    return out


def link_events(mode_t: float) -> tuple[str, list[dict[str, Any]]] | None:
    """The link log (host/link/linklog.py) of the hub that ran a tape: the one holding the tape's `mode` line's time. None: not here."""
    for path in sorted((paths.state_dir() / "links").glob("link-*.jsonl"), reverse=True):
        events = _link_log(path)
        if any(e.get("kind") == "mode" and abs(e.get("t", -1e9) - mode_t) < 0.05 for e in events):
            return path.name, events
    return None


def stalls(events: list[dict[str, Any]], t0: float, secs: float) -> list[dict[str, Any]]:
    """The host's stalls and faults of the run that began at t0 (and the 3 s after it: a fault can follow its end), s since t0."""
    out = []
    for e in events:
        fault = e.get("kind") == "state" and e.get("state") == "fault"
        if (str(e.get("kind", "")).endswith("_stall") or fault) and 0 <= e.get("t", -1e9) - t0 <= secs + 3:
            out.append({"t_s": round(e["t"] - t0, 2), "kind": "fault" if fault else e["kind"], "ms": e.get("ms")})
    return out


def targets(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The tape's log lines that moved the target (host/served/realtarget.py)."""
    return [e for e in events if e.get("type") == "log" and e.get("what") == "target"]


def returns(events: list[dict[str, Any]], t0: float, ts: np.ndarray, r: np.ndarray) -> dict[str, Any]:
    """Each time the target came back to the centre (the tape's `target` events: host.client --disturb): how far out the ball was, and how
    long until it rested there again (None: not before the next disturbance). In the seen samples' time ts (s from t0) and distance r."""
    moves = [(e["t"] - t0, math.hypot(e["fields"]["x"], e["fields"]["y"])) for e in targets(events)]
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


def _jumps(ts: np.ndarray, off: np.ndarray, cuts: list[float]) -> int:
    """Frames that moved over 30 mm within 30 ms (no ball does), counted between target moves: the offset from the target jumps with the target."""
    return sum(int(((np.diff(ts[a:b]) < 0.03) & (np.hypot(*np.diff(off[a:b], axis=0).T) > 30.0)).sum()) for a, b in between(ts, cuts))


def summary(t: np.ndarray, off: np.ndarray, pose: np.ndarray, cuts: list[float] | None = None) -> dict[str, Any]:
    """The run from the ball's offset to its target (`off`, mm), `cuts` the target moves (s since t[0])."""
    ok = np.isfinite(off[:, 0])
    ts, r = t[ok] - t[0], np.hypot(*off[ok].T)
    tilt = _tilt(pose)
    start, spans, found = None, [], []
    for a, b in between(ts, cuts or []):
        rest = next((k for k in range(a, b) if rests(ts[:b], r[:b], k)), None)
        if rest is None:
            continue
        start = float(ts[rest]) if start is None else start
        ev = [(a + i, a + k, rests(ts[a:b], r[a:b], k)) for i, k in pushes(ts[a:b], r[a:b])]
        found += ev
        spans += zip([rest, *(k for _, k, _ in ev)], [*(i for i, _, _ in ev), b], strict=False)
    return {
        "secs": round(float(t[-1] - t[0]), 2),
        "seen_pct": round(float(ok.mean()) * 100, 1),
        "start_r_mm": round(float(r[0])),
        "centred_after_s": None if start is None else round(start, 2),
        "quiet": _quiet(ts, r, spans),
        "max_tilt_deg": round(float(np.nanmax(tilt)), 2),
        "detector_jumps": _jumps(ts, off[ok], cuts or []),
        "pushes": [_push(t - t[0], tilt, ts, r, *one) for one in found],
    }


def _quiet(ts: np.ndarray, r: np.ndarray, spans: list[tuple[int, int]]) -> dict[str, float]:
    """The longest stretch between a rest and the next push or target move, less its first second (which still settles)."""
    a, b = max(spans, key=lambda ab: ts[ab[1] - 1] - ts[ab[0]] if ab[1] > ab[0] else 0.0, default=(0, 0))
    a = int(np.searchsorted(ts, ts[a] + 1.0)) if b > a else a
    if b <= a:
        return {}
    return {
        "from_s": round(float(ts[a]), 2),
        "to_s": round(float(ts[b - 1]), 2),
        "median_mm": round(float(np.median(r[a:b])), 1),
        "max_mm": round(float(r[a:b].max()), 1),
    }


def _push(since: np.ndarray, tilt: np.ndarray, ts: np.ndarray, r: np.ndarray, i: int, k: int, back: bool) -> dict[str, Any]:
    """One push's row: from the sighting `i` past FAR to `k` where it rests again (`back`; not: back_s is None)."""
    w = (since >= ts[i]) & (since <= ts[k])
    return {
        "t_s": round(float(ts[i]), 2),
        "peak_mm": round(float(r[i : k + 1].max())),
        "back_s": round(float(ts[k] - ts[i]), 2) if back else None,
        "max_tilt_deg": round(float(tilt[w].max()), 1),
    }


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


def _spread(values: list[float]) -> dict[str, float]:
    a = np.array(values)
    return {} if not len(a) else {"median": round(float(np.median(a)), 2), "p90": round(float(np.percentile(a, 90)), 2), "max": float(a.max())}


def _every(docs: list[dict[str, Any]], *keys: str) -> list[dict[str, Any]]:
    """The entries of every run's list at `keys` (a run without it has none)."""
    out: list[dict[str, Any]] = []
    for d in docs:
        for key in keys[:-1]:
            d = d.get(key, {})
        out += d.get(keys[-1], [])
    return out


def pooled(docs: list[dict[str, Any]]) -> dict[str, Any]:
    """Several runs' returns, pushes, goal steps and stalls as one set."""
    each = _every(docs, "returns", "each")
    back = [r["back_s"] for r in each if r["back_s"] is not None]
    ev, moves, held = _every(docs, "pushes"), _every(docs, "steps", "each"), _every(docs, "stalls")
    clean = [s for s in moves if s["outside_at_s"] is None]
    rested = [p["back_s"] for p in ev if p["back_s"] is not None]
    return {
        "runs": len(docs),
        "returns": len(each),
        "recovered": len(back),
        "back_s": _spread(back),
        "peak_mm": _spread([r["peak_mm"] for r in each if r["peak_mm"] is not None]),
        "seen_pct": [d["seen_pct"] for d in docs],
        "detector_jumps": sum(d["detector_jumps"] for d in docs),
        "pushes": {"n": len(ev), "rested": len(rested), "back_s": _spread(rested)},
        "steps": {"n": len(moves), **tracking.step_totals(moves)},
        "steps_undisturbed": {"n": len(clean), **tracking.step_totals(clean)},
        "stalls": {k: sum(s["kind"] == k for s in held) for k in sorted({s["kind"] for s in held})},
    }


class BallTape(NamedTuple):
    """One tape's ball: its file, `RunLog` and document, the ball head's frame indices, their times, the ball's centre on the plate (mm, NaN: unseen),
    the pose setpoint at each, and the target moves (t, x, y)."""

    file: Path
    run: RunLog
    document: Any
    keep: np.ndarray
    t: np.ndarray
    xy: np.ndarray
    pose: np.ndarray
    marks: list[tuple[float, float, float]]


def read_ball(name: str, cam: Camera, center: np.ndarray, radius_mm: float) -> BallTape:
    """The one reader of a tape's ball (a file or a record name of this state dir): what `analyse` and the scorecard (bench/card) both read."""
    file = inputs.file_of(name)
    run, document = RunLog.read_tape(file)
    keep = ball_frames(run, float(tape.run_meta(document.header)["camera"]["tau_s"]))
    t, xy, pose = ball_path(run, cam, center, radius_mm, keep)
    marks = [(e["t"], e["fields"]["x"], e["fields"]["y"]) for e in targets(document.events)]
    return BallTape(file, run, document, keep, t, xy, pose, marks)


def analyse(name: str, cam: Camera, rig: dict[str, Any], radius_mm: float) -> tuple[ballplots.Run, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, list]]:
    """One tape read back: its `Run` (with the report), and (frame times, ball positions, offsets to the target, poses, pixels)."""
    file, run, document, keep, t, xy, pose, marks = read_ball(name, cam, np.asarray(rig["platform"]["center"], float), radius_mm)
    off = xy - goals_at(t, marks)
    ok = np.isfinite(xy[:, 0])
    ts, r = t[ok] - t[0], np.hypot(*off[ok].T)
    doc = {"tape": file.name, **summary(t, off, pose, [m[0] - t[0] for m in marks])}
    kicks = outside_force(t, xy, pose, rig["platform"]["radius"] - radius_mm) - t[0]
    kicks = kicks[kicks >= 0.5]  # (at the start the ball may be rolling in and the plate leaving home)
    doc["outside_s"] = episodes(kicks)
    for p in doc["pushes"]:
        p["outside"] = bool(((kicks > p["t_s"] - 0.5) & (kicks < p["t_s"] + 0.3)).any())
    if marks:
        doc["returns"] = returns(document.events, float(t[0]), t[ok] - t[0], np.hypot(*xy[ok].T))
        doc["steps"] = goal_steps(t, xy, marks, kicks)
    _add_stalls(doc, document.events, t)
    return ballplots.Run(file.name.split(".")[0], float(t[0]), ts, r, doc), (t, xy, off, pose, [run.frame_px[i] for i in keep])


def goal_steps(t: np.ndarray, xy: np.ndarray, marks: list[tuple[float, float, float]], kicks: np.ndarray) -> dict[str, Any]:
    """host/base/tracking.py step_score of the run, each step with when (s into it) something outside first pushed the ball."""
    ok = np.isfinite(xy[:, 0])
    steps = tracking.step_score(t[ok], xy[ok], marks)
    moves = np.array([m[0] for m in marks]) - t[0]
    for step in steps["each"]:  # (step_score's clock starts at the first sighting, this report's at the first frame)
        # the move's own time: a rounded one can put the next target's first frame into this step
        step["t_s"] = float(moves[np.abs(moves - step["t_s"] - float(t[ok][0] - t[0])).argmin()])
    ends = [*(s["t_s"] for s in steps["each"][1:]), float(t[ok][-1] - t[0])]
    for step, end in zip(steps["each"], ends, strict=False):
        hit = kicks[(kicks >= step["t_s"]) & (kicks < end)]
        step["outside_at_s"] = round(float(hit[0]) - step["t_s"], 2) if len(hit) else None
    return steps


def _add_stalls(doc: dict[str, Any], events: list[dict[str, Any]], t: np.ndarray) -> None:
    """The stalls and faults of the hub that ran the tape, when its link log is here."""
    mode_t = next((e["t"] for e in events if e.get("type") == "log" and e.get("what") == "mode"), None)
    found = None if mode_t is None else link_events(mode_t)
    if found is not None:
        doc["link_log"], doc["stalls"] = found[0], stalls(found[1], float(t[0]), float(t[-1] - t[0]))


def names(patterns: list[str]) -> list[str]:
    """Record-name patterns as this state dir's tapes, oldest first; anything else as given."""
    out: list[str] = []
    for p in patterns:
        hits = sorted(paths.tapes_dir().glob(f"{p}.tape.*"), key=lambda f: f.stat().st_mtime) if "*" in p else []
        if "*" in p and not hits:
            raise SystemExit(f"no tape matches {p} in {paths.tapes_dir()}")
        out += [str(f) for f in hits] or [p]
    return out


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="bench.ballrun", description="Recorded Balance runs read back.")
    ap.add_argument("tape", nargs="+", help="tape files, record names or patterns of them; several are also pooled (all.json and the session figures)")
    ap.add_argument("-o", "--out", type=Path, help="write summary.json and the figures here (and the annotated video, when there is one)")
    ap.add_argument("--video", type=Path, help="camd's video of the run (default: <board dir>/<name> when it is there)")
    inputs.add_args(ap)
    ap.add_argument("--ball", default="tennis", choices=list(BALLS))
    a = ap.parse_args(argv)
    runs, seen = [], []
    tapes = names(a.tape)
    rig: dict[str, Any] = {}
    for name in tapes:
        file, rig, cam = inputs.of(name, a.rig, a.calib)  # (the rig and camera this run had: its record's)
        run, data = analyse(str(file), cam, rig, BALLS[a.ball].radius * 1000)
        runs.append(run)
        seen.append((placed(data[0], data[1]), np.isfinite(data[1][:, 0])))
        print(json.dumps(run.doc, indent=1))
        if a.out is not None:
            write_run(run, data, a.out if len(tapes) == 1 else a.out / run.name, a.video)
    if len(runs) > 1:
        print(json.dumps(pooled([r.doc for r in runs]), indent=1))
    if a.out is not None:
        write_session(runs, seen, float(rig["platform"]["radius"]), a.out)


def write_run(run: ballplots.Run, data: tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, list], out: Path, video: Path | None) -> None:
    """One run's summary.json, distance figure and, when camd's video of it is there, the annotated video."""
    t, xy, off, pose, pixels = data
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps(run.doc, indent=1) + "\n")
    ballplots.distance(t, np.hypot(*off.T), _tilt(pose), run.doc, out / "distance.png")
    video = video or paths.board_dir() / camd_name(run.name)
    if (video / "video.avi").exists():
        annotate(video, t, xy, pose, pixels, out)


def write_session(runs: list[ballplots.Run], seen: list[tuple[np.ndarray, np.ndarray]], radius_mm: float, out: Path) -> None:
    """The figures over all the runs: every goal step, every push and, for several runs, the session, where the detector missed and the pooled numbers."""
    docs = [r.doc for r in runs]
    out.mkdir(parents=True, exist_ok=True)
    if _every(docs, "steps", "each"):
        ballplots.steps(runs, tracking.STEP_TOL_MM, out / "steps.png")
    if _every(docs, "pushes"):
        ballplots.recoveries(runs, BALL_REST, out / "pushes.png")
    if len(docs) > 1:
        (out / "all.json").write_text(json.dumps(pooled(docs), indent=1) + "\n")
        logs = {d.get("link_log") for d in docs}
        ballplots.session(runs, len(logs) == 1 and None not in logs, out / "session.png")
        ballplots.miss_map(seen, out / "misses.png", radius_mm)


if __name__ == "__main__":
    main()
