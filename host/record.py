"""Recorded runs for the replay page (web/replay.html): balance trials on
the simulated machine (balance/scenarios.py), sampled for drawing.

    uv run python -m host.record [golf/flick …] [-o design/out/runs]   # default: every scenario × ball
    uv run python -m host.record tennis/rally --hits 36 [--seed 1]     # a wall rally (rally/record.py), run to 36 hits

Each run is design/out/runs/<ball>-<scenario>.json:
    name, label, case, metrics (balance/scenarios.py), target (mm),
    ball: {kind, radius mm}, plate_top (mm above the platform center at
    home: where the ball sits), t (s, 0 = the ball placed),
    pose, setpoint ([x, y, z mm, roll, pitch, yaw deg]: the plate's true
    pose, the host's setpoint), joints, setpoint_joints (6×6 rad
    [leg][A, Rc, R1, Rr, R2, R3] each: the machine's, read off the MuJoCo state,
    and the setpoint's, solved on the host (space/platform.py) along the run:
    what the page draws, no IK there; continuous in time, so the page
    interpolates them; 3 times the rest of a run's bytes: 143 → 566 kB),
    ball_pos (world mm), ball_quat (w, x, y, z),
    truth, est (the ball and the host's estimate of it, plate frame mm;
    null before the filter has a frame),
    frames: [exposure t, ready t, x, y] the host's reading of each frame
    with the ball (plate frame mm)
and index.json lists every run there: [{name, label}], newest first.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from balance import joints
from balance.ball import BALLS
from balance.control import ControlSpec
from balance.plant import ASSETS, Plant
from balance.scenarios import NAMED, run
from space.platform import Platform

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "design" / "out" / "runs"
LABELS = {
    "offset": "let go at rest 72 mm out",
    "flick": "flicked at 400 mm/s",
    "push": "pushed by a finger for 0.5 s",
    "drop": "dropped from 30 mm, moving sideways",
    "level": "on a mis-leveled pose 0 (roll 1.5°, pitch −1°)",
}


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


def record(ball: str, name: str) -> dict:
    m, log = run(NAMED[name], ball, seed=1)
    frames = [[round(f.t - (log["t0"]), 5), round(f.ready - log["t0"], 5), *np.round(f.xy, 4).tolist()]
              for f in log["frames"] if f.xy is not None]
    rig = json.loads((ASSETS / "rig.json").read_text())
    return {"name": f"{ball}-{name}", "label": f"{ball} ball, {LABELS[name]}", "case": NAMED[name],
            "metrics": m, "target": list(ControlSpec().target),
            "ball": {"kind": ball, "radius": BALLS[ball].radius * 1e3}, "plate_top": plate_top(),
            "t": np.round(log["t"], 5).tolist(), "pose": _rows(log["pose"]), "setpoint": _rows(log["cmd"]),
            "joints": joints.rounded(log["joints"]), "setpoint_joints": joints.rounded(setpoint_joints(rig, log["cmd"])),
            "ball_pos": _rows(log["ball"]), "ball_quat": _rows(log["quat"], 6),
            "truth": _rows(log["pos"]), "est": _rows(log["est_pos"]), "frames": frames}


def write_index(out: Path) -> None:
    runs = sorted((f for f in out.glob("*.json") if f.name != "index.json"),
                  key=lambda f: f.stat().st_mtime, reverse=True)
    index = [{"name": f.stem, "label": json.loads(f.read_text())["label"]} for f in runs]
    (out / "index.json").write_text(json.dumps(index))


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("runs", nargs="*", help="ball/scenario, e.g. golf/flick (default: all)")
    ap.add_argument("-o", "--out", type=Path, default=OUT)
    ap.add_argument("--hits", type=int, default=12, help="tennis/rally: the hits it runs to (its cap)")
    ap.add_argument("--seed", type=int, default=1, help="tennis/rally: the machine's seed")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    todo = [r.split("/") for r in args.runs] or [[b, n] for b in BALLS for n in NAMED]
    for ball, name in todo:
        if (ball, name) == ("tennis", "rally"):  # the wall rally (rally/record.py; not in the default list: ~30 s a 12 hits)
            from rally.record import record as rally
            rec = rally(args.hits, args.seed)
            line = f"{rec['metrics']['hits']} hits, ended: {rec['metrics']['end']}"
        else:
            rec = record(ball, name)
            s = rec["metrics"]["settle"]
            line = f"settle {'never' if s is None else f'{s:.2f} s'}"
        (args.out / f"{rec['name']}.json").write_text(json.dumps(rec))
        print(f"{rec['name']:18} {len(rec['t'])} samples, {line}")
    write_index(args.out)
    print(f"-> {args.out}")


if __name__ == "__main__":
    main()
