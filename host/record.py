"""The replay page's runs (web/replay.html): one hwc.run/1 writer for every recorder (evals/record.py's simulated trials,
host/served/realrecord.py's recordings, host/tapes/tape_export.py). The document's fields: evals/record.py."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
from hwc import run as hwcrun

from space.platform import Platform

from core import paths
from . import robotjson

FPS = 200  # a sample every 5 ms


def rows(a: np.ndarray, digits: int = 4) -> list:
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


def write_doc(out: Path, doc: dict, rig: dict | None = None) -> Path:
    """<out>/<name>.json, checked against the robot document of `rig` (default: the built assets' rig.json; hwc.run.write: a NaN or
    inf in q, base or extra, which is a run that diverged, and a mismatch are refused with a ConfigError), and <out>/index.json made
    again. The one writer of the replay page's runs (evals/record.py, host/served/realrecord.py, host/tapes/tape_export.py)."""
    robot = robotjson.robot_of(json.loads(paths.rig_json().read_text()) if rig is None else rig)
    path = hwcrun.write(out / f"{doc['name']}.json", doc, robot)
    hwcrun.write_index(out)
    return path
