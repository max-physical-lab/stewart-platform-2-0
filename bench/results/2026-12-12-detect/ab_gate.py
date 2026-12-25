"""A recorded run's video through today's detector and the host's own Balance, with and without the gate.

    PYTHONPATH=. uv run python bench/results/2026-12-12-detect/ab_gate.py TAPE CALIB VIDEO_DIR [OUT.npz [T ...]]

VIDEO_DIR: the run's video.avi (half size) and rows.jsonl (the board directory the trial recorded; not committed: camera
frames), or `-`: the sightings the run itself recorded (pixels only: no diameter, so no height check). Open loop (the recorded plate pose stays the input): it shows what is found, what is refused and what the law would
command from the same data.

A record of that day: "today's" is commit 08a244c15. Run it there; under a later law it stops.
"""

import json
import sys
from collections import Counter
from pathlib import Path

import cv2
import numpy as np

from bench import ballrun, ballvideo
from core.rig import rig_of
from control.balancer import Balancer, ControlSpec
from control.ballgate import AIR_MM
from host.machine.balllag import ball_lag
from host.rules.applied import Applied
from host.session.modes import Balance
from host.tapes import tape
from hw.camera import Camera, Frame
from kin.crank import pose_rotation
from vision import cli
from vision.detect import Detector
from vision.source import VideoSource


def detections(video: Path, cam, radius: float, exp: np.ndarray) -> list[tuple[float, np.ndarray | None, float | None]]:
    """Per video frame: (exposure on the tape's clock, the ball's model pixel, its diameter), tracked as the sensor does."""
    mono = np.array([json.loads(x)["mono"] for x in (video / "rows.jsonl").read_text().splitlines()])
    offset = ballvideo.clock_offset(mono, exp)
    det = Detector(cli._spec({**cli.DEFAULTS, **cli.ball_gate(cam, radius)}), cam.f, (cam.cx, cam.cy))
    cap = VideoSource(str(video / "video.avi"))
    out, hist = [], []
    for m in mono:
        grab = cap.read()
        if grab is None or grab.image is None:
            break
        t = float(m - offset)
        gray = cv2.resize(cv2.cvtColor(grab.image, cv2.COLOR_BGR2GRAY), (1280, 960), interpolation=cv2.INTER_CUBIC)
        prior = None
        if hist and t - hist[-1][0] <= 0.06:  # (vision/sensor.py's own prior)
            t1, u, v, d = hist[-1]
            k = (t - t1) / (t1 - hist[0][0]) if t1 > hist[0][0] else 0.0
            prior = (u + k * (u - hist[0][1]), v + k * (v - hist[0][2]), max(d + k * (d - hist[0][3]), 1.0))
        got = det.detect(gray, prior)
        if got is not None:
            hist = [*hist, (t, float(got.px[0]), float(got.px[1]), got.d_px)][-2:]
        out.append((t, None, None) if got is None else (t, got.px, got.d_px))
    return out


def replay(cam, ball, frames: list[Frame], times, sent, center: np.ndarray, gated: bool) -> tuple[np.ndarray, list]:
    """The host's Balance fed `frames` at the recorded ticks: (its command per tick, the gate's verdicts (t, verdict, xy, height))."""
    radius = ball.radius * 1000

    class Host:
        setpoint = sent[0]

        def belief(self, t):
            pose = sent[min(int(np.searchsorted(times, t)), len(times) - 1)]
            return pose_rotation(*pose[3:]), center + pose[:3]

        def reads(self, t, base):
            return None

    host = Host()
    pivot = np.array([0.0, 0.0, cam.plate_top + (1 + ball.k) * radius])
    law = Balancer(
        ball.k, pivot, 12.0, ControlSpec(), lag=ball_lag("tennis")
    )  # (12.0: the tilt cap these runs had, ControlSpec.tilt_max then)
    mode = Balance(law, ball.k, radius, cam, lag=law.lag, log=False)
    why: list = []
    judge = mode.gate.judge

    def told(t: float, xy, height: float | None) -> str:
        if not gated:  # the host before the gate: only a ball in the air is not read
            return "air" if height is not None and height > AIR_MM else "track"
        why.append((t, judge(t, xy, height), xy, height))
        return why[-1][1]

    setattr(mode.gate, "judge", told)  # noqa: B010 (the instrument: the class's own method is what is measured)
    out, j = np.zeros((len(times), 6)), 0
    for i in range(1, len(times)):
        host.setpoint = sent[i - 1]
        while j < len(frames) and frames[j].ready <= times[i]:
            mode.frame(frames[j], host)
            j += 1
        out[i] = mode.pose(float(times[i]), host)
    return out, why


def report(old: np.ndarray, new: np.ndarray, why: list, rel: np.ndarray, t0: float, at: tuple[str, ...]) -> None:
    print(f"verdicts {dict(Counter(r for _, r, _, _ in why))}")
    big = np.flatnonzero(np.abs(new - old)[:, 3:5].max(1) > 1.0)
    print(
        f"  command differs > 1 deg on {len(big)} of {len(rel)} ticks"
        + (f", {rel[big[0]]:.2f}..{rel[big[-1]]:.2f} s" if len(big) else "")
    )
    where = [np.searchsorted(rel, float(w)) for w in at]
    print(
        "  pitch (deg) without/with the gate:",
        "  ".join(f"{rel[i]:.2f}s {old[i, 4]:+.1f}/{new[i, 4]:+.1f}" for i in where),
    )
    for t, r, xy, h in why:
        if r != "track" and (r != "unconfirmed" or at):
            print(
                f"  {r:11s} t {t - t0:7.3f}  xy ({xy[0]:6.1f}, {xy[1]:6.1f})  height {np.nan if h is None else h:6.1f}"
            )


def main(
    tape_path: str, calib: str, video: str, out: str | None = None, *at: str
) -> None:  # at: run times to print the command at
    run, doc = ballrun.RunLog.read_tape(Path(tape_path))
    rig = rig_of()
    applied = Applied.load(calib)
    cam, ball = applied.camera(Camera(rig)), ballrun.BALLS["tennis"]
    center = np.asarray(rig["platform"]["center"], float)
    to_model = applied.pixel_map(cam)
    keep = ballrun.ball_frames(run, float(tape.run_meta(doc.header)["camera"]["tau_s"]))
    exp, ready = np.asarray(run.frame_truth_t, float)[keep], np.asarray(run.frame_t, float)[keep]
    lag = float(np.median(ready - exp))  # exposure to the host having it, for the video frames the tape lacks
    if video == "-":  # (already the model's pixels)
        found = [
            (float(run.frame_truth_t[i]), None if run.frame_px[i] is None else np.asarray(run.frame_px[i][0]), None)
            for i in keep
        ]
        to_model = np.asarray
    else:
        found = detections(Path(video), cam, ball.radius * 1000, exp)
    frames = [
        Frame(t, t + lag, None if px is None else np.asarray(to_model(px)).reshape(2), np.zeros(3), d_px=d)
        for t, px, d in found
    ]
    times, sent = run.tick_t, run.setpoint
    old, _ = replay(cam, ball, frames, times, sent, center, False)
    new, why = replay(cam, ball, frames, times, sent, center, True)
    seen = sum(f.px is not None for f in frames)
    print(f"video frames {len(frames)}, detections {seen} ({seen / len(frames):.1%})", end=", ")
    report(old, new, why, times - float(exp[0]), float(exp[0]), at)
    if out:
        det = [
            [t, np.nan, np.nan, np.nan] if px is None else [t, *px, np.nan if d is None else d] for t, px, d in found
        ]
        np.savez_compressed(out, t=times, old=old, new=new, det=np.array(det))


if __name__ == "__main__":
    main(*sys.argv[1:])
