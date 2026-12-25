"""The ball detector's scorecard: clips of recordings with where the ball was in each frame (or nowhere), read the way the real sensor reads them.

    uv run python -m bench.detecteval cut NAME --clip pp-lamp0 --at 5 --secs 3 --radius 20 [--gone 1.6 --ignore U,V] [--still U,V]    # <state>/board/NAME and its tape
    uv run python -m bench.detecteval empty DIR --clip empty-lamp1 [--at 5 --secs 3 --ignore U,V]   # camd snaps or video with no ball to be found
    uv run python -m bench.detecteval sheet -o DIR                                               # each clip's truth drawn, to be looked at
    uv run python -m bench.detecteval score --balls JSON [--detect DETECTOR] [--confirm N] [--base SCORES] [-o SCORES]   # then per ball and scene

Clips live outside the repo (they show the room): SP2_DETECT_EVAL, else ~/sp2-state/fixtures/detect-eval, beside the camera's calibration. A clip
is <name>.npz: the frames (camd's own JPEGs, byte for byte; a recording's are half size), their times, the ball's model pixel in each (NaN: not
known) and whether it is `gone` (not to be found: a reading at its pixel, if it has one, is then neither right nor wrong, any other is false; a
ball half hidden). The truth is what the live detector tracked, gaps up to GAP_S filled and jumps dropped: what it saw wrong for longer is taken
for the ball, so look at the sheet. The gate is the ball each clip was recorded with: `score --balls` maps each clip's name
to a name in hw/ball.py, and a clip it does not name fails the score (no default ball: #1168).

Three readings: `search` every SEARCH_EVERY-th frame by itself; `acquire` from every ACQUIRE_STEP_S a fresh VisionSensor until it first tells a
ball (how long to the right one, and how often something else is told first, which a track would then hold); `sensor` the clip through one
VisionSensor (search, then track): what balance is told. --confirm sets VisionSensor's CONFIRM (1: every search answer is told).
A group is the clips that share a name up to its trailing "-N" (one ball in one scene; never averaged across groups). Its rates carry a 95 %
interval over BLOCK_S blocks of its frames; with --base, the change from that run and the interval of the change, block by block."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import sys
from pathlib import Path
from types import ModuleType
from typing import Any, NamedTuple, cast

import cv2
import numpy as np

from bench import ballrun as br
from bench import ballvideo
from core import paths
from core.rig import rig_of
from host.rules.applied import Applied
from hw.ball import BALLS, BENCH
from hw.camera import Camera, Frame
from vision import cli
from vision import detect as current
from vision.score import is_hit
from vision import sensor as vision_sensor
from vision.sensor import VisionSensor
from vision.source import Grab, Source, Want, always, packets

GAP_S, JUMP_PX = (
    0.6,
    60.0,
)  # truth: gaps up to this are filled from both sides; a point this far from its neighbors' median is dropped
ACQUIRE_STEP_S = 0.5
SEARCH_EVERY = 4  # the search is scored at 30 Hz of a 120 fps recording
BLOCK_S, DRAWS = 0.5, 2000  # a group's intervals: block bootstrap
CODE = {"hit": "h", "miss": "m", "false": "f", "quiet": "q", "unknown": "u"}
RATES = (("search", "miss"), ("search", "false"), ("sensor", "hit"), ("sensor", "false"))


class Scene(NamedTuple):
    """The camera the clips are read with: the board's model, and the detector's pixels -> model pixels (host/rules/applied.py)."""

    cam: Camera
    to_model: Any


class Clip(NamedTuple):
    jpeg: list[np.ndarray]  # per frame, the JPEG's bytes
    t: np.ndarray  # s
    truth: np.ndarray  # (n, 2) model px; NaN: not known
    radius: float  # mm
    gone: np.ndarray  # (n,) bool: no ball to be found there


def clips_dir() -> Path:
    return Path(os.environ.get("SP2_DETECT_EVAL", "~/sp2-state/fixtures/detect-eval")).expanduser()


def scene(calibration: Path) -> Scene:
    applied = Applied.load(calibration)
    cam = applied.camera(Camera(rig_of()))
    return Scene(cam, applied.pixel_map(cam))


def full(jpeg: np.ndarray) -> np.ndarray:
    """The frame, gray, at the camera's own 1280 px width (a recording's is half that)."""
    frame = cv2.imdecode(jpeg, cv2.IMREAD_GRAYSCALE)
    assert frame is not None  # (cut from a recording that decodes)
    return frame if frame.shape[1] >= 1280 else cv2.resize(frame, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)


def save(out: Path, name: str, clip: Clip) -> None:
    out.mkdir(parents=True, exist_ok=True)
    ends = np.cumsum([len(j) for j in clip.jpeg])
    np.savez(
        out / f"{name}.npz",
        jpeg=np.concatenate(clip.jpeg),
        ends=ends,
        t=clip.t,
        truth=clip.truth,
        radius=np.array(clip.radius),
        gone=clip.gone,
    )
    (out / "calibration.json").write_bytes(paths.calibration_path().read_bytes())
    known = int((np.isfinite(clip.truth[:, 0]) & ~clip.gone).sum())
    print(f"{name}: {len(clip.jpeg)} frames, ball known in {known}, gone in {int(clip.gone.sum())}")


def load(path: Path) -> Clip:
    with np.load(path) as z:
        return Clip(np.split(z["jpeg"], z["ends"][:-1]), z["t"], z["truth"], float(z["radius"]), z["gone"])


def truth_of(t: np.ndarray, at: np.ndarray, px: np.ndarray) -> np.ndarray:
    """The ball at each frame time `t` from the tracked positions `px` (n × 2) seen at times `at`: NaN where none is near enough."""
    near = np.array([np.median(px[max(i - 5, 0) : i + 6], axis=0) for i in range(len(px))])
    keep = np.hypot(*(px - near).T) <= JUMP_PX
    at, px = at[keep], px[keep]
    out = np.full((len(t), 2), np.nan)
    for i, x in enumerate(t):
        j = int(np.searchsorted(at, x))
        before, after = x - (at[j - 1] if j else -np.inf), (at[j] if j < len(at) else np.inf) - x
        if min(before, after) <= 0.012 or before + after <= GAP_S:
            out[i] = [np.interp(x, at, px[:, k]) for k in (0, 1)]
    return out


def placed(truth: np.ndarray, where: np.ndarray, raw: str | None) -> np.ndarray:
    """`truth` with the frames `where` holding the hand-given point `raw` (raw full-size px "u,v"; None: not known)."""
    truth[where] = (
        np.nan
        if raw is None
        else scene(paths.calibration_path()).to_model([float(x) + 0.5 for x in raw.split(",")])[
            0
        ]  # (a hand-given point is OpenCV's pixel; the map takes the detector's)
    )
    return truth


def span(video: Path, at: float, secs: float) -> tuple[list[np.ndarray], np.ndarray]:
    """`secs` of a camd recording from `at` s into it: the frames' JPEG packets and their host times."""
    mono = np.array([json.loads(x)["mono"] for x in (video / "rows.jsonl").read_text().splitlines()])
    lo, hi = (int(i) for i in np.searchsorted(mono - mono[0], [at, at + secs]))
    frames = packets(str(video / "video.avi"), lo, hi)
    if not frames:
        raise SystemExit(f"{video.name}: no frames {at}..{at + secs} s into it (it is {mono[-1] - mono[0]:.0f} s)")
    return frames, mono[lo : lo + len(frames)]


def cut(
    name: str, clip: str, at: float, secs: float, radius: float, gone_s: float, ignore: str | None, still: str | None
) -> None:
    b = br.read_ball(
        name, scene(paths.calibration_path()).cam, np.asarray(rig_of()["platform"]["center"], float), radius
    )
    seen = [(x, b.run.frame_px[i][0]) for x, i in zip(b.t, b.keep, strict=True) if b.run.frame_px[i] is not None]
    video = paths.board_dir() / name  # (with --still the tape still sets the clock)
    frames, mono = span(video, at, secs)
    offset = ballvideo.clock_offset(
        np.array([json.loads(x)["mono"] for x in (video / "rows.jsonl").read_text().splitlines()]), b.t
    )
    t = mono - offset
    if still is None:
        truth = truth_of(t, np.array([x for x, _ in seen]), np.array([p for _, p in seen], float))
    else:  # (a ball that lies still and that the detector never saw)
        truth = placed(np.zeros((len(t), 2)), np.ones(len(t), bool), still)
    gone = t - t[0] < gone_s
    save(clips_dir(), clip, Clip(frames, t - t[0], placed(truth, gone, ignore), radius, gone))


def empty(src: Path, clip: str, at: float, secs: float, ignore: str | None) -> None:
    """A clip with no ball: camd's snaps (a folder of *.jpg, taken as 30 a second), or `secs` of a camd video from `at`."""
    if (src / "video.avi").is_file():
        frames, mono = span(src, at, secs)
        t = mono - mono[0]
    else:
        frames = [np.fromfile(p, np.uint8) for p in sorted(src.glob("*.jpg"))]
        t = np.arange(len(frames)) / 30
    gone = np.ones(len(frames), bool)
    save(
        clips_dir(),
        clip,
        Clip(frames, t, placed(np.zeros((len(t), 2)), gone, ignore), BALLS[BENCH].radius * 1000, gone),
    )


class ClipSource(Source):
    """A clip's frames, full size, on its own clock."""

    virtual = True

    def __init__(self, clip: Clip, first: int = 0):
        self.clip, self.i, self.info = clip, first, {}
        self.t, self.done = float(clip.t[first]), False

    def now(self) -> float:
        return self.t

    def read(self, want: Want = always) -> Grab | None:
        if self.done or self.i >= len(self.clip.jpeg):
            return None
        i, self.i = self.i, self.i + 1
        self.t = float(self.clip.t[i])
        return Grab(full(self.clip.jpeg[i]), self.t, self.t, i)


def verdict(px: np.ndarray | None, d_px: float, truth: np.ndarray, gone: bool, ball_d: float) -> str:
    """hit | false | miss | quiet (nothing to find, nothing said) | unknown (the ball's place is not known here). px: model pixels."""
    if gone:
        if px is None:
            return "quiet"
        return "unknown" if np.isfinite(truth[0]) and np.hypot(*(px - truth)) <= ball_d else "false"
    if not np.isfinite(truth[0]):
        return "unknown"
    if px is None:
        return "miss"
    return "hit" if is_hit(np.hypot(*(px - truth)), 0.5 * ball_d, d_px / ball_d) else "false"


def first_told(clip: Clip, view: Scene, detector, first: int) -> tuple[float, Frame] | None:
    """(its time, the frame) of the first ball a fresh sensor tells from frame `first` on; None: none."""
    source, found = ClipSource(clip, first), []

    def seen(_gray: np.ndarray, f: Frame, g: Grab) -> None:
        if f.px is not None and not found:
            found.append((g.t_recv, f))
            source.done = True

    sensor = VisionSensor(source, view.cam, detector, probe=seen, autostart=False)
    sensor.start()
    sensor.ended.wait()
    sensor.update()
    return found[0] if found else None


def jitter(px: list) -> list[float]:
    """px: each hit's distance from the quadratic through its 12 neighbors' run (None: no hit): what the measurement adds to a smooth path."""
    out, k = [], np.arange(13.0) - 6
    for i in range(6, len(px) - 6):
        w = px[i - 6 : i + 7]
        if not any(p is None for p in w):
            y = np.array(w)
            out.append(float(np.hypot(*(y[6] - np.polyfit(k, y, 2)[2]))))
    return out


def load_detect(path: Path | None) -> ModuleType:
    if path is None:
        return current
    spec = importlib.util.spec_from_file_location("vision.detect_ab", path)
    assert spec is not None and spec.loader is not None, path
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def score_clip(clip: Clip, view: Scene, mod: ModuleType, ball: str) -> dict:
    gate = cli.ball_gate(view.cam, BALLS[ball].radius_mm)
    ball_d = cli.ball_gate(view.cam, clip.radius)["d_expect"]

    def detector():
        return mod.Detector(mod.DetectorSpec(**gate), view.cam.f, (view.cam.cx, view.cam.cy))

    def judge(px: np.ndarray | None, d_px: float, i: int) -> tuple[str, float]:
        at, truth = None if px is None else view.to_model(px).reshape(-1), clip.truth[i]
        v = verdict(at, d_px, truth, bool(clip.gone[i]), ball_d)
        return v, float(np.hypot(*(at - truth))) if v == "hit" else np.nan

    det, search, err = detector(), [], []
    for i in range(0, len(clip.jpeg), SEARCH_EVERY):
        r = det.detect(full(clip.jpeg[i]))
        v, e = judge(None, 0.0, i) if r is None else judge(r.px, r.d_px, i)
        search.append(v)
        err += [e] if v == "hit" else []
    sensor = VisionSensor(ClipSource(clip), view.cam, detector(), keep=len(clip.jpeg), autostart=False)
    sensor.start()
    sensor.ended.wait()
    sensor.update()  # (raises what the thread died of)
    told, path = [], []
    for i, (f, _) in enumerate(sensor.log):
        v, _ = judge(f.px, f.d_px or 0.0, i)
        told.append(v)
        path.append(f.px if v == "hit" else None)
    waits, wrong, starts = [], 0, 0
    for at in np.arange(0.0, max(float(clip.t[-1]) - ACQUIRE_STEP_S, 1e-9), ACQUIRE_STEP_S):
        starts += 1
        first = first_told(clip, view, detector(), int(np.searchsorted(clip.t, at)))
        if first is None:
            continue
        t, f = first
        v, _ = judge(f.px, f.d_px or 0.0, int(np.searchsorted(clip.t, t)))
        wrong += v == "false"
        if v == "hit":
            waits.append(round(t - float(at), 3))
    return {
        "search": "".join(CODE[v] for v in search),
        "acquire": {"starts": starts, "right": len(waits), "wrong_first": wrong, "wait_s": waits},
        "sensor": "".join(CODE[v] for v in told),
        "err_px": err,
        "jitter_px": jitter(path),
    }


def line(name: str, r: dict) -> str:
    def rate(verdicts: str, k: str) -> str:
        n = len(verdicts) - verdicts.count("u")
        return f"{100 * verdicts.count(CODE[k]) / n:5.1f}" if n else "    -"

    def mid(values: list[float]) -> str:
        return f"{np.median(values):5.2f}" if values else "    -"

    a = r["acquire"]
    wait = f"{mid(a['wait_s'])} p95 {np.percentile(a['wait_s'], 95):4.2f}" if a["wait_s"] else "    - p95    -"
    return (
        f"{name:18s} search hit {rate(r['search'], 'hit')} false {rate(r['search'], 'false')}"
        f" | acquire {a['right']:3d}/{a['starts']:<3d} wrong {a['wrong_first']:2d} wait {wait}"
        f" | sensor hit {rate(r['sensor'], 'hit')} false {rate(r['sensor'], 'false')} | err {mid(r['err_px'])} jitter {mid(r['jitter_px'])} px"
    )


def blocks(results: list[dict], key: str, want: str) -> np.ndarray:
    """(n, 2) per BLOCK_S of the clips' `key` verdicts: how many are `want`, how many are judged."""
    per = int(BLOCK_S * 120) // (SEARCH_EVERY if key == "search" else 1)
    cut_up = [r[key][i : i + per] for r in results for i in range(0, len(r[key]), per)]
    return np.array([[b.count(CODE[want]), len(b) - b.count("u")] for b in cut_up], float)


def share(counts: np.ndarray) -> np.ndarray:
    total = counts.sum(axis=-2)
    return 100 * total[..., 0] / np.maximum(total[..., 1], 1)


def cell(rng: np.random.Generator, results: list[dict], base: list[dict] | None, key: str, want: str) -> str:
    """One rate of a group of clips, %, with its block-bootstrap interval: the rate's own, or its change from `base`'s."""
    now = blocks(results, key, want)
    draw = rng.integers(0, len(now), (DRAWS, len(now)))
    was = None if base is None else blocks(base, key, want)
    lo, hi = np.percentile(share(now[draw]) if was is None else share(now[draw]) - share(was[draw]), [2.5, 97.5])
    delta = "" if was is None else f" Δ{share(now) - share(was):+.1f}"
    return f"{key} {want} {share(now):5.1f}{delta} [{lo:.1f}, {hi:.1f}]"


def groups(results: dict[str, dict], base: dict[str, dict] | None) -> list[str]:
    """One line per ball and scene: miss and false of the search, hit and false of the sensor (%, with intervals), acquisition, error."""
    rng, out = np.random.default_rng(0), []
    names: dict[str, list[str]] = {}
    for clip in sorted(results):
        names.setdefault(re.sub(r"-\d+$", "", clip), []).append(clip)
    for name, clips in names.items():
        got, was = [results[c] for c in clips], None if base is None else [base[c] for c in clips]
        cells = [cell(rng, got, was, key, want) for key, want in RATES]
        waits = [w for r in got for w in r["acquire"]["wait_s"]]
        err = [e for r in got for e in r["err_px"]]
        acq = f"acquire p95 {np.percentile(waits, 95):.2f} s" if waits else "acquire -"
        wrong = sum(r["acquire"]["wrong_first"] for r in got)
        out.append(
            f"{name:14s} ({len(clips)}) "
            + " | ".join(cells)
            + f" | {acq} wrong {wrong} | err {np.median(err) if err else float('nan'):.2f} px"
        )
    return out


def score(detect: Path | None, confirm: int | None, base: Path | None, out: Path | None, balls: dict[str, str]) -> None:
    clips = sorted(clips_dir().glob("*.npz"))
    unnamed = [p.stem for p in clips if p.stem not in balls]
    if unnamed:
        raise SystemExit(f"no ball in --balls for {', '.join(unnamed)}: name the ball each clip's recording ran with")
    view, mod, results = scene(clips_dir() / "calibration.json"), load_detect(detect), {}
    if confirm is not None:
        vision_sensor.CONFIRM = confirm
    for path in clips:
        results[path.stem] = score_clip(load(path), view, mod, balls[path.stem])
        print(line(path.stem, results[path.stem]), flush=True)
    print("\n".join(["", *groups(results, None if base is None else json.loads(base.read_text()))]))
    if out is not None:
        out.write_text(json.dumps(results) + "\n")


def sheet(out: Path, cols: int = 6, rows: int = 5) -> None:
    """One picture per clip: cols × rows of its frames, a circle where the truth says the ball is (the ball's own size)."""
    view = scene(clips_dir() / "calibration.json")
    out.mkdir(parents=True, exist_ok=True)
    for path in sorted(clips_dir().glob("*.npz")):
        clip = load(path)
        d = cli.ball_gate(view.cam, clip.radius)["d_expect"]
        tiles = []
        for i in np.linspace(0, len(clip.jpeg) - 1, cols * rows).astype(int):
            tile = cv2.cvtColor(cv2.resize(full(clip.jpeg[i]), (640, 480)), cv2.COLOR_GRAY2BGR)
            if not clip.gone[i] and np.isfinite(
                clip.truth[i, 0]
            ):  # (model px on a raw picture: off by the lens's distortion there, a few px)
                cv2.circle(tile, (int(clip.truth[i, 0] / 2), int(clip.truth[i, 1] / 2)), int(d / 4), (0, 255, 255), 1)
            cv2.putText(tile, f"{clip.t[i]:.2f}", (6, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 1)
            tiles.append(cv2.resize(tile, (320, 240)))
        cv2.imwrite(
            str(out / f"{path.stem}.jpg"), np.vstack([np.hstack(tiles[k * cols : (k + 1) * cols]) for k in range(rows)])
        )


def _balls_of(text: str) -> dict[str, str]:
    """--balls: a JSON object from each clip's name to the ball it was recorded with, a name in hw/ball.py's BALLS."""
    raw: object = json.loads(text)
    if not isinstance(raw, dict):
        raise argparse.ArgumentTypeError('a JSON object, e.g. {"pp-bias-0": "pingpong"}')
    balls = cast(dict[str, str], raw)
    unknown = sorted({b for b in balls.values() if b not in BALLS})
    if unknown:
        raise argparse.ArgumentTypeError(f"not in hw/ball.py: {', '.join(unknown)}")
    return balls


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="bench.detecteval", description="The ball detector scored on recorded clips.")
    sub = ap.add_subparsers(dest="verb", required=True)
    c = sub.add_parser("cut", help="a clip from a recording and its tape")
    c.add_argument("name")
    c.add_argument("--clip", required=True)
    c.add_argument("--radius", type=float, default=BALLS[BENCH].radius * 1000, help="the clip's ball, mm")
    c.add_argument("--gone", type=float, default=0.0, help="s from the clip's start with no ball to be found")
    c.add_argument("--still", help="raw full-size px u,v of a ball lying still that no tape saw")
    e = sub.add_parser("empty", help="a clip with no ball, from snaps or a camd video")
    e.add_argument("src", type=Path)
    e.add_argument("--clip", required=True)
    for p in (c, e):
        p.add_argument("--at", type=float, default=0.0, help="s into the recording")
        p.add_argument("--secs", type=float, default=3.0)
        p.add_argument(
            "--ignore",
            help="raw full-size px u,v of what is left of a ball not to be found: a reading there is not judged",
        )
    s = sub.add_parser("score", help="every clip")
    s.add_argument("--balls", type=_balls_of, required=True, help="JSON: clip name -> the ball it was recorded with")
    s.add_argument("--detect", type=Path, help="another detect.py to score (A/B)")
    s.add_argument("--confirm", type=int, help="VisionSensor's CONFIRM instead of its own")
    s.add_argument(
        "--base", type=Path, help="an earlier -o file: each rate's change from it, with the interval of the change"
    )
    s.add_argument("-o", "--out", type=Path)
    h = sub.add_parser("sheet", help="the clips' truth, drawn")
    h.add_argument("-o", "--out", type=Path, required=True)
    a = ap.parse_args(argv)
    if a.verb == "cut":
        cut(a.name, a.clip, a.at, a.secs, a.radius, a.gone, a.ignore, a.still)
    elif a.verb == "empty":
        empty(a.src, a.clip, a.at, a.secs, a.ignore)
    elif a.verb == "score":
        score(a.detect, a.confirm, a.base, a.out, a.balls)
    else:
        sheet(a.out)


if __name__ == "__main__":
    main()
