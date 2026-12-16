"""Recorded runs for the replay page (web/replay.html): balance trials on
the simulated machine (evals/scenarios.py), sampled for drawing.

    uv run python -m evals.record [golf/flick …] [-o <runs_dir>]   # default: every scenario × ball

Each run is <runs_dir>/<ball>-<scenario>.json (core/paths.py: design/out/runs unless SP2_STATE_DIR), an hwc.run/1 file (hwc/run.py; the replay page is hwc's, web/replay/):
    schema, name, label, robot/robot_hash/scene (host/rules/robotjson.py: the rig read as an hwc.robot/1 document), fps (200: a
    sample every 5 ms), t (s, 0 = the ball placed),
    q (the machine's joints, rad, read off the MuJoCo state: 36 per sample, leg-major [leg][A, Rc, R1, Rr, R2, R3], the wire's q),
    base [{pose: [x, y, z mm, roll, pitch, yaw deg]}] (the plate's true pose),
    extra (one entry per sample): setpoint (the host's setpoint pose), setpoint_joints (6×6 rad: the setpoint's, solved on the
    host (space/tracked_platform.py) along the run, one IK branch tracked from the last, unwrapped in time: what the page draws for the
    ghost, no IK there; the page interpolates them), ball_pos (world mm), ball_quat (w, x, y, z), truth, est (the ball and the
    host's estimate of it, plate frame mm; null before the filter has a frame),
    meta: case, metrics (evals/scenarios.py), target (mm), ball: {kind, radius mm}, plate_top (mm above the platform center
    at home: where the ball sits), wall (the wall fit, when a step made one), frames: [exposure t, ready t, x, y] the host's reading of each frame with
    the ball (plate frame mm)
and index JSON lists every run there: [{name, label}], newest first. Files recorded before hwc.run/1 are refused by the page
(record them again).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
from hwc.project import ConfigError

from control.balancer import ControlSpec
from evals.scenarios import NAMED, run
from core import paths
from host.served.tape_export import rows, run_doc, setpoint_joints, write_doc
from plant import joints
from hw.ball import BALLS
from plant.plant import Plant
from core.rig import rig_of

LABELS = {
    "offset": "let go at rest 72 mm out",
    "flick": "flicked at 400 mm/s",
    "push": "pushed by a finger for 0.5 s",
    "drop": "dropped from 30 mm, moving sideways",
    "level": "on a mis-leveled pose 0 (roll 1.5°, pitch −1°)",
}


def plate_top() -> float:
    return Plant(None).plate_top


def record(ball: str, name: str) -> dict:
    m, log = run(NAMED[name], ball, seed=1)
    frames = [
        [round(f.t - (log["t0"]), 5), round(f.ready - log["t0"], 5), *np.round(f.xy, 4).tolist()]
        for f in log["frames"]
        if f.xy is not None
    ]
    rig = rig_of()
    return run_doc(
        rig,
        name=f"{ball}-{name}",
        label=f"{ball} ball, {LABELS[name]}",
        t=np.round(log["t"], 5).tolist(),
        pose=rows(log["pose"]),
        setpoint=rows(log["cmd"]),
        q=joints.rounded(log["joints"]),
        setpoint_joints=joints.rounded(setpoint_joints(rig, log["cmd"])),
        ball_pos=rows(log["ball"]),
        ball_quat=rows(log["quat"], 6),
        truth=rows(log["pos"]),
        est=rows(log["est_pos"]),
        meta={
            "kind": "sim-ball",
            "case": NAMED[name],
            "metrics": m,
            "target": list(ControlSpec().target),
            "ball": {"kind": ball, "radius": BALLS[ball].radius_mm},
            "plate_top": plate_top(),
            "frames": frames,
        },
    )


def record_all(todo: list[list[str]], out: Path) -> list[str]:
    """Record each [ball, scenario] into `out` and list them all (index JSON). A run that cannot be recorded (diverged: a NaN in
    q, base or extra; a setpoint that does not close) is reported on stderr and skipped: the others are still written and listed.
    -> the names of those not recorded."""
    out.mkdir(parents=True, exist_ok=True)
    failed: list[str] = []
    for ball, name in todo:
        try:
            rec = record(ball, name)
            s = rec["meta"]["metrics"]["settle"]
            line = f"settle {'never' if s is None else f'{s:.2f} s'}"
            write_doc(out, rec)
        except (ConfigError, RuntimeError) as e:
            failed.append(f"{ball}-{name}")
            print(f"{ball}-{name}: NOT recorded\n{e}", file=sys.stderr)
            continue
        print(f"{rec['name']:18} {len(rec['t'])} samples, {line}")
    print(f"-> {out}")
    return failed


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("runs", nargs="*", help="ball/scenario, e.g. golf/flick (default: all)")
    ap.add_argument("-o", "--out", type=Path, default=paths.runs_dir())
    args = ap.parse_args()
    todo = [r.split("/") for r in args.runs] or [[b, n] for b in BALLS for n in NAMED]
    if failed := record_all(todo, args.out):
        sys.exit(f"{len(failed)} of {len(todo)} runs not recorded: {', '.join(failed)}")


if __name__ == "__main__":
    main()
