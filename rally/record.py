"""A recorded wall rally for the replay page (web/replay.html), host/record.py's format (hwc.run/1) -> design/out/runs/tennis-rally.json.

One rally/trial.py run (the stage-1 setup, a nominal machine, `--seed`), sampled every 5 ms: the plate's pose, the
host's setpoint, the joints (the machine's, and the setpoint's solved on the host: host/record.py setpoint_joints),
the ball (world mm, quaternion), plus `wall` (distance m, azimuth deg, height of the aim m: the page draws the face).
`metrics` carries the rally's (hits, end) and the keys the page's Balance readout shows (settle none).

    sh tools/lane.sh -m 1.2 1 uv run python -m rally.record [--hits 12] [--seed 1]
"""

from __future__ import annotations

import argparse
import json

import numpy as np

from balance import joints
from balance.ball import BALLS
from balance.plant import ASSETS
from balance.wall import Wall
from hwc.run import write_index

from host.record import OUT, _rows, plate_top, run_doc, setpoint_joints, write_run

from .bench import AZ, D, H
from .orbit import Setup
from .trial import run


def record(hits: int = 12, seed: int = 1) -> dict:
    """The run's replay file (host/record.py's format; `uv run python -m host.record tennis/rally` calls it too)."""
    setup = Setup(Wall(distance=D, azimuth=AZ), H)
    m, log = run(setup, seed=seed, max_hits=hits, record=True)
    assert log is not None
    rig = json.loads((ASSETS / "rig.json").read_text())
    tilt = np.hypot(log["setpoint"][:, 3], log["setpoint"][:, 4])
    per = m.pop("per_hit")
    meta = {"kind": "sim-ball", "case": {"wall": [D, AZ], "height": H, "seed": seed},
            "metrics": {**m, "settle": None, "max_r": float(np.hypot(*log["truth"].T).max()), "peak_tilt": float(tilt.max()),
                        "hop": 0.0, "lost": False, "per_hit": per},
            "target": [0.0, 0.0], "ball": {"kind": "tennis", "radius": BALLS["tennis"].radius * 1e3},
            "plate_top": plate_top(), "wall": {"distance": D, "azimuth": AZ, "height": H}, "frames": []}
    return run_doc(rig, name="tennis-rally", label=f"tennis ball, wall rally ({m['hits']} hits, {m['end']})", t=np.round(log["t"], 5).tolist(),
                   pose=_rows(log["pose"]), setpoint=_rows(log["setpoint"]), q=joints.rounded(log["joints"]),
                   setpoint_joints=joints.rounded(setpoint_joints(rig, log["setpoint"])), ball_pos=_rows(log["ball"]),
                   ball_quat=_rows(log["quat"], 6), truth=_rows(log["truth"]), est=[[None, None]] * len(log["t"]), meta=meta)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hits", type=int, default=12)
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()
    rec = record(a.hits, a.seed)
    OUT.mkdir(parents=True, exist_ok=True)
    write_run(OUT, rec)
    write_index(OUT)
    print(f"tennis-rally: {len(rec['t'])} samples, {rec['meta']['metrics']['hits']} hits, {rec['meta']['metrics']['end']} -> {OUT}")


if __name__ == "__main__":
    main()
