"""The RL model's law: what rl/fit.py measured on the full virtual machine, and what it was measured from.

design/out/rl/law.json holds the fitted pose-space drive response per DOF
(ω, ζ, delay), the pose-space inertia, the host's balance geometry (base,
pivot, cap) and the filter's lag, stamped with `inputs`: a hash of every file
the full machine was built from (rig.json, servo.json, motion_space.json,
stewart.xml) plus the servo override a sysid refit hands the Plant
(ident/validate.py refit_world → Plant(servo=…)). The env refuses a law
whose stamp is not what those files hash to now, as the host refuses a stale
delivery.json: rl.fit after every refit, then train.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "web" / "assets"
LAW = ROOT / "design" / "out" / "rl" / "law.json"
INPUTS = ("rig.json", "servo.json", "motion_space.json", "stewart.xml")
DOFS = ("x", "y", "z", "roll", "pitch", "yaw")


def inputs(servo: dict | None = None, ball: str = "golf", assets: Path = ASSETS) -> str:
    """The stamp: sha256 over the machine's files, the servo override and the ball."""
    h = hashlib.sha256()
    for name in INPUTS:
        h.update(name.encode())
        h.update((assets / name).read_bytes())
    h.update(json.dumps(servo or {}, sort_keys=True).encode())
    h.update(ball.encode())
    return h.hexdigest()[:16]


def load(path: Path = LAW, servo: dict | None = None, check: bool = True) -> dict:
    """The law; refused when the machine it was fitted on is not the one the files describe now."""
    if not path.exists():
        raise RuntimeError(f"no {path.relative_to(ROOT)}: run `uv run python -m rl.fit`")
    law = json.loads(path.read_text())
    if check and law["inputs"] != (now := inputs(servo, law["ball"])):
        raise RuntimeError(f"{path.name} was fitted on inputs {law['inputs']}, the files hash to {now}: "
                           "run `uv run python -m rl.fit` (a refit machine needs a refit RL model)")
    return law


def save(law: dict, path: Path = LAW) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(law, indent=1) + "\n")
