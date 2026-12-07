"""Judge golden: host/cal/skipwatch.Model on fixed synthetic frames. Run from the worktree root:
    uv run python -I tests/make_skipwatch_judge_golden.py <out JSON>
The committed tests/skipwatch_judge_golden.json was generated from base 9666fcab (before the board frame went through boardfit.BoardCal);
tests/test_skipwatch_judge.py holds the judge to it.

Each case: a baseline (camera offset, board placement, rod lengths, a lens with distortion, through_cover and surface varied), a still
(q, ids, raw px) built from the model's own projection plus noise and one belt tooth, and the judge's outputs (e, rms) plus the model's
board corners and camera geometry. Floats are written with repr, so the fixture is exact."""

import json
import math
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

import numpy as np

sys.path.insert(0, str(Path.cwd()))
from host.calrun import skipwatch as SW
from host.sense.marker import pixels
from hw.camera import Camera
from vision.intrinsics import Intrinsics
from vision.target import Target

rig = json.loads(Path("web/assets/rig.json").read_text())


def hidden(rig: dict, local: np.ndarray) -> np.ndarray:
    """The paper board's seat shadow (retired with its backing disc): corners within 20.5 mm of a seat's screw hole were left out of the
    golden's stills. Kept so this script still writes the committed file."""
    c = np.asarray(rig["platform"]["center"], float)
    h = np.array([np.asarray(p, float)[:2] - c[:2] for leg in rig["legs"] for p in leg["plate_holes"]])
    return np.linalg.norm(local[:, None, :2] - h[None], axis=2).min(1) < 20.5


CASES: list[dict[str, Any]] = [
    dict(seed=3, through_cover=True, surface="top", square=19.5, dist=[-0.2, 0.05, 1e-3, -2e-3, 0.01]),
    dict(seed=11, through_cover=False, surface="top", square=21.0, dist=[-0.15, 0.03, 0.0, 0.0, 0.0]),
    dict(seed=29, through_cover=True, surface="under", square=19.5, dist=[0.0, 0.0, 0.0, 0.0, 0.0]),
]
out = {"rig_sha": None, "cases": []}
for c in CASES:
    rng = np.random.default_rng(c["seed"])
    cam0 = Camera(rig)
    tgt = Target(square=c["square"], surface=c["surface"])
    intr = Intrinsics(cam0.K, np.array(c["dist"]), (cam0.w, cam0.h), 0.25, 40, c["through_cover"])
    bl = SW.Baseline(
        [*rng.normal(0, 1.5, 3).tolist(), *rng.normal(0, 0.5, 3).tolist()],
        [0.4, -0.3, 0.6, 0.002],
        rng.normal(0, 3, 6).tolist(),
        intr.to_json(),
        0.6,
        38,
        asdict(tgt),
    )
    m = SW.Model(rig, bl)
    ids = np.flatnonzero(~hidden(rig, m.L))
    pose = np.array([2.0, -3.0, 4.0, 1.0, -1.0, 2.0]) + rng.normal(0, 1.0, 6)
    px = pixels(pose, m.cam, m.L[ids]) + rng.normal(0, 0.15, (len(ids), 2))
    q = m.ik.solve(pose)
    q[int(rng.integers(6))] -= math.radians(1.125)
    e, rms = m.crank_error(q, ids, px)
    probe = np.array([[10.0, -5.0, 40.0], [1.0, 2.0, 3.0]])
    proj = [m.cam.project(m.cam.center + p, np.eye(3)) for p in probe]
    out["cases"].append(
        {
            "baseline": {"cam": bl.cam, "board": bl.board, "rod_mm": bl.rod_mm, "intr": bl.intr, "rms_px": bl.rms_px, "stills": bl.stills, "target": bl.target},
            "still": {"q": q.tolist(), "ids": ids.tolist(), "px": px.tolist()},
            "expect": {
                "e": e.tolist(),
                "rms": rms,
                "L": m.L.tolist(),
                "proj": [np.asarray(p).tolist() for p in proj],
                "cam": [m.cam.f, m.cam.cover_t, m.cam.plate_t, m.cam.plate_top],
            },
        }
    )
Path(sys.argv[1]).write_text(json.dumps(out, indent=1) + "\n")
print(sys.argv[1], len(out["cases"]), "cases", [len(c["still"]["ids"]) for c in out["cases"]])
