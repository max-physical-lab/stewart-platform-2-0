"""How well the host knows the ball (camera + Kalman filter), open loop.

The plate wobbles (roll and pitch sines, `amp_deg`) under a ball let go off
center; the host streams those poses and runs the sensor and estimator
(host/session/simtrial.py), reading frames with its belief of the plate pose
(`belief`: its setpoint 4 ms earlier, or the setpoint; host/session/host.py). Compared
with the truth:
- frame: each frame's position against where the ball was at its exposure;
- estimate: the filter's position and velocity for *now* against now;
- latest: the newest frame taken as now (no latency compensation).

    uv run python -m evals.sensing [-o DIR]  (default: core/paths.out_dir("balance"))
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from core import paths
from host.session.simtrial import Trial
from plant.plant import Plant
from hw.camera import CameraSpec

SETTLE = 0.4  # s before errors count (the filter's first frames)


def wobble(amp_deg: float = 1.5):
    def policy(t: float, _est: dict) -> np.ndarray:
        return np.array([0, 0, 0, amp_deg * np.sin(2 * np.pi * 1.0 * t), amp_deg * np.sin(2 * np.pi * 0.8 * t + 1), 0])

    return policy


def check(
    ball: str = "golf", belief: str = "lagged", duration: float = 1.5, seed: int = 1, camera: CameraSpec | None = None
) -> dict:
    p = Plant(ball)
    camera = CameraSpec() if camera is None else camera
    trial = Trial(p, wobble(), camera=camera, seed=seed, belief=belief)
    t0 = p.t  # the run's start: the machine's boot has taken plant time
    p.place_ball((20, -10))
    log = trial.run(duration)
    keep = log["t"] > t0 + SETTLE
    frames = [f for f in log["frames"] if f.t > t0 + SETTLE]
    seen = [f for f in frames if f.xy is not None]
    meas = np.array([f.xy - f.truth for f in seen])
    est = (log["est_pos"] - log["pos"])[keep]
    vel = (log["est_vel"] - log["vel"])[keep]
    # the newest frame at each logged instant, taken as the present
    ready = np.array([f.ready for f in seen])
    latest = []
    for t, truth in zip(log["t"][keep], log["pos"][keep], strict=True):
        i = np.searchsorted(ready, t, side="right") - 1
        if i >= 0:
            latest.append(seen[i].xy - truth)
    rms = lambda a: np.sqrt(np.mean(np.asarray(a) ** 2, axis=0)).tolist()
    return {
        "ball": ball,
        "belief": belief,
        "latency": camera.latency,
        "fps": camera.fps,
        "noise_px": camera.noise_px,
        "seen": len(seen) / max(1, len(frames)),
        "frame_rms": rms(meas),
        "frame_max": np.abs(meas).max(0).tolist(),
        "est_rms": rms(est),
        "est_max": np.abs(est).max(0).tolist(),
        "vel_rms": rms(vel),
        "latest_rms": rms(latest),
        "speed_max": float(np.abs(log["vel"][keep]).max()),
        "trace": {
            "t": log["t"].tolist(),
            "pos": log["pos"][:, 0].tolist(),
            "est": log["est_pos"][:, 0].tolist(),
            "frames": [[f.t, f.ready, f.xy[0]] for f in seen],
        },
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("-o", "--out", type=Path, default=paths.out_dir("balance"))
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    res = {f"{b}/{belief}": check(b, belief) for b in ("golf", "pingpong") for belief in ("lagged", "command")}
    (args.out / "sensing.json").write_text(json.dumps(res))
    for k, r in res.items():
        print(
            f"{k:18} seen {r['seen']:.0%}  frame rms {np.round(r['frame_rms'], 3)} mm  "
            f"now: estimate {np.round(r['est_rms'], 3)} mm, {np.round(r['vel_rms'], 1)} mm/s; "
            f"latest frame {np.round(r['latest_rms'], 2)} mm  (speed ≤ {r['speed_max']:.0f} mm/s)"
        )
    from evals.plots import sensing_figure  # lazy: defers matplotlib

    sensing_figure(res["golf/command"], args.out)
    print(f"-> {args.out}")


if __name__ == "__main__":
    main()
