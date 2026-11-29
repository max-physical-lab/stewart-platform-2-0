"""Recorded runs for the replay page (web/replay.html): balance trials on
the simulated machine (balance/scenarios.py), sampled for drawing.

    uv run python -m host.record [golf/flick …] [-o <runs_dir>]   # default: every scenario × ball
    uv run python -m host.record tennis/rally --hits 36 [--seed 1]     # a wall rally (rally/record.py), run to 36 hits

Each run is <runs_dir>/<ball>-<scenario>.json (host/paths.py: design/out/runs unless SP2_STATE_DIR), an hwc.run/1 file (hwc/run.py; the replay page is hwc's, web/replay/):
    schema, name, label, robot/robot_hash/scene (host/robotjson.py: the rig read as an hwc.robot/1 document), fps (200: a
    sample every 5 ms), t (s, 0 = the ball placed),
    q (the machine's joints, rad, read off the MuJoCo state: 36 per sample, leg-major [leg][A, Rc, R1, Rr, R2, R3], the wire's q),
    base [{pose: [x, y, z mm, roll, pitch, yaw deg]}] (the plate's true pose),
    extra (one entry per sample): setpoint (the host's setpoint pose), setpoint_joints (6×6 rad: the setpoint's, solved on the
    host (space/platform.py) along the run, one IK branch tracked from the last, unwrapped in time: what the page draws for the
    ghost, no IK there; the page interpolates them), ball_pos (world mm), ball_quat (w, x, y, z), truth, est (the ball and the
    host's estimate of it, plate frame mm; null before the filter has a frame),
    meta: case, metrics (balance/scenarios.py), target (mm), ball: {kind, radius mm}, plate_top (mm above the platform center
    at home: where the ball sits), wall (a rally's), frames: [exposure t, ready t, x, y] the host's reading of each frame with
    the ball (plate frame mm)
and index.json lists every run there: [{name, label}], newest first. Files recorded before hwc.run/1 are refused by the page
(record them again).
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
from hwc import run as hwcrun
from hwc.project import ConfigError

from balance import joints
from balance.ball import BALLS
from balance.control import ControlSpec
from balance.plant import ASSETS, Plant
from balance.scenarios import NAMED, run
from space.platform import Platform

from . import paths, robotjson

OUT = paths.runs_dir()  # read at import: the -o default
LABELS = {
    "offset": "let go at rest 72 mm out",
    "flick": "flicked at 400 mm/s",
    "push": "pushed by a finger for 0.5 s",
    "drop": "dropped from 30 mm, moving sideways",
    "level": "on a mis-leveled pose 0 (roll 1.5°, pitch −1°)",
}
FPS = 200  # a sample every 5 ms


def _rows(a: np.ndarray, digits: int = 4) -> list:
    return [[None if np.isnan(x) else round(float(x), digits) for x in r] for r in a]


def setpoint_joints(rig: dict, cmd) -> np.ndarray:
    """The joint vector of each setpoint (n×6×6 rad), one IK branch tracked along the run (each from the
    last), unwrapped in time: the page interpolates between samples."""
    P, out = Platform(rig), []
    for pose in cmd:
        r = P.solve(pose)
        if not r.ok:
            legs = np.flatnonzero(~r.legs_ok).tolist()
            raise RuntimeError(f"the setpoint {np.round(pose, 3).tolist()} does not close (legs {legs})")
        out.append(r.q)
    return np.unwrap(np.array(out), axis=0)


def plate_top() -> float:
    return Plant(None).plate_top


def _finite(x):
    """`x` with a NaN or inf number as null, through dicts and lists: a metric that has no value (a rally's `per_hit` estimate age
    before the filter had one) is not a diverged run. Only meta goes through this; q, base and extra stay strict (hwc.run.write)."""
    if isinstance(x, float):
        return x if math.isfinite(x) else None
    if isinstance(x, dict):
        return {k: _finite(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_finite(v) for v in x]
    return x


def run_doc(rig: dict, *, name: str, label: str, t, pose, setpoint, q, setpoint_joints, meta: dict, fps: float = FPS,
            ball_pos=None, ball_quat=None, truth=None, est=None) -> dict:
    """The hwc.run/1 document of one run: the machine's q (36 per sample, from the 6×6 of each) and base pose, this machine's own
    per-sample arrays under `extra` (the ball's, when there is one: a script of the served machine has none), what is not per sample under
    `meta`. The arrays come in the digits the page draws them in."""
    flat = [[x for leg in row for x in leg] for row in q]
    ball = {"ball_pos": ball_pos, "ball_quat": ball_quat, "truth": truth, "est": est}
    return hwcrun.make(robotjson.robot_of(rig), name=name, label=label, fps=fps, scene=robotjson.SCENE, t=t, q=flat,
                       base=[{"pose": p} for p in pose], meta=_finite(meta),
                       extra={"setpoint": setpoint, "setpoint_joints": setpoint_joints, **{k: v for k, v in ball.items() if v is not None}})


def write_run(out: Path, rec: dict) -> None:
    """<out>/<name>.json, checked against the rig's robot document (hwc.run.write: a NaN or inf in q, base or extra, which is a
    run that diverged, and a mismatch are refused with a ConfigError)."""
    rig = json.loads((ASSETS / "rig.json").read_text())
    hwcrun.write(out / f"{rec['name']}.json", rec, robotjson.robot_of(rig))


def record(ball: str, name: str) -> dict:
    m, log = run(NAMED[name], ball, seed=1)
    frames = [[round(f.t - (log["t0"]), 5), round(f.ready - log["t0"], 5), *np.round(f.xy, 4).tolist()]
              for f in log["frames"] if f.xy is not None]
    rig = json.loads((ASSETS / "rig.json").read_text())
    return run_doc(rig, name=f"{ball}-{name}", label=f"{ball} ball, {LABELS[name]}", t=np.round(log["t"], 5).tolist(),
                   pose=_rows(log["pose"]), setpoint=_rows(log["cmd"]), q=joints.rounded(log["joints"]),
                   setpoint_joints=joints.rounded(setpoint_joints(rig, log["cmd"])), ball_pos=_rows(log["ball"]),
                   ball_quat=_rows(log["quat"], 6), truth=_rows(log["pos"]), est=_rows(log["est_pos"]),
                   meta={"kind": "sim-ball", "case": NAMED[name], "metrics": m, "target": list(ControlSpec().target),
                         "ball": {"kind": ball, "radius": BALLS[ball].radius * 1e3}, "plate_top": plate_top(), "frames": frames})


def record_all(todo: list[list[str]], out: Path, hits: int = 12, seed: int = 1) -> list[str]:
    """Record each [ball, scenario] into `out` and list them all (index.json). A run that cannot be recorded (diverged: a NaN in
    q, base or extra; a setpoint that does not close) is reported on stderr and skipped: the others are still written and listed.
    -> the names of those not recorded."""
    out.mkdir(parents=True, exist_ok=True)
    failed: list[str] = []
    for ball, name in todo:
        try:
            if (ball, name) == ("tennis", "rally"):  # the wall rally (rally/record.py; not in the default list: ~30 s a 12 hits)
                from rally.record import record as rally
                rec = rally(hits, seed)
                line = f"{rec['meta']['metrics']['hits']} hits, ended: {rec['meta']['metrics']['end']}"
            else:
                rec = record(ball, name)
                s = rec["meta"]["metrics"]["settle"]
                line = f"settle {'never' if s is None else f'{s:.2f} s'}"
            write_run(out, rec)
        except (ConfigError, RuntimeError) as e:
            failed.append(f"{ball}-{name}")
            print(f"{ball}-{name}: NOT recorded\n{e}", file=sys.stderr)
            continue
        print(f"{rec['name']:18} {len(rec['t'])} samples, {line}")
    hwcrun.write_index(out)
    print(f"-> {out}")
    return failed


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("runs", nargs="*", help="ball/scenario, e.g. golf/flick (default: all)")
    ap.add_argument("-o", "--out", type=Path, default=OUT)
    ap.add_argument("--hits", type=int, default=12, help="tennis/rally: the hits it runs to (its cap)")
    ap.add_argument("--seed", type=int, default=1, help="tennis/rally: the machine's seed")
    args = ap.parse_args()
    todo = [r.split("/") for r in args.runs] or [[b, n] for b in BALLS for n in NAMED]
    if failed := record_all(todo, args.out, args.hits, args.seed):
        sys.exit(f"{len(failed)} of {len(todo)} runs not recorded: {', '.join(failed)}")


if __name__ == "__main__":
    main()
