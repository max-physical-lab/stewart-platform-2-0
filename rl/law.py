"""The RL model's law: what rl/fit.py measured on the full virtual machine, and what it was measured from.

design/out/rl/law.json holds the fitted pose-space drive response per DOF
(ω, ζ, delay), the pose-space inertia, the host's balance geometry (base,
pivot, cap) and the filter's lag, stamped with `inputs`: a hash of
- every file the full machine is built from (rig.json, servo.json,
  motion_space.json, stewart.xml);
- the machine's overrides, `machine`: the drive a sysid refit describes
  (ident/validate.py refit_world → ident/sim.py World: Plant(servo=…) and
  the rotor inertia j0), stored in the law itself;
- the ball;
- the code the fit runs (source/closure.py code_fingerprint of rl/fit.py's
  import closure: the plant's constants, the host's rate and lags, fit_lag,
  the excitation).
The env, the evaluation and the deployed actor refuse a law whose stamp is
not what those hash to now, as the host refuses a stale delivery.json:
rl.fit after every refit, then train (an actor carries its law's stamp,
rl/policy.py).
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
from pathlib import Path

from source.closure import code_fingerprint, imports

from . import region

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "web" / "assets"
LAW = Path(os.environ.get("SP2_LAW") or ROOT / "design" / "out" / "rl" / "law.json")  # SP2_LAW: a candidate region's (rl/region.py)
INPUTS = ("rig.json", "servo.json", "motion_space.json", "stewart.xml")
DOFS = ("x", "y", "z", "roll", "pitch", "yaw")


@functools.cache
def code() -> str:
    """The fit's code: rl/fit.py and every repo module it imports, transitively."""
    return code_fingerprint(sorted(imports(["rl/fit.py"]) | {"rl/fit.py"}))


def machine(override: dict | None) -> dict:
    """{"servo": dict | None, "j0": float | None}: a refit file is either that or a bare servo dict."""
    o = dict(override or {})
    if set(o) <= {"servo", "j0"}:
        return {"servo": o.get("servo"), "j0": o.get("j0")}
    return {"servo": o, "j0": None}


def inputs(mach: dict | None = None, ball: str = "golf", assets: Path = ASSETS, fit: dict | None = None) -> str:
    """The stamp: sha256 over the machine's files, its overrides, the ball, the fit's code and settings (fit: {seeds,
    duration}: they change the corrections, so a law of 3 seeds is not one of 2), the region."""
    h = hashlib.sha256()
    for name in INPUTS:
        h.update(name.encode())
        h.update((assets / name).read_bytes())
    h.update(json.dumps(machine(mach), sort_keys=True).encode())
    h.update(ball.encode())
    h.update(code().encode())
    h.update(region.source())  # the region's content, not just its code: the fit's excitation spans it
    if fit is not None:
        h.update(json.dumps(fit, sort_keys=True).encode())
    return h.hexdigest()[:16]


def fit_settings(law: dict) -> dict:
    """The fit's settings a law was made with (its stamp hashes them)."""
    return {"seeds": law.get("seeds"), "duration": law.get("duration")}


def load(path: Path = LAW, check: bool = True) -> dict:
    """The law; refused when the machine it was fitted on is not the one its own inputs describe now."""
    if not path.exists():
        raise RuntimeError(f"no {path}: run `uv run python -m rl.fit`")
    law = json.loads(path.read_text())
    if check and law["inputs"] != (now := inputs(law.get("machine"), law["ball"], fit=fit_settings(law))):
        raise RuntimeError(f"{path.name} was fitted on inputs {law['inputs']}, its machine files, overrides and the fit's "
                           f"code hash to {now}: run `uv run python -m rl.fit` (a refit machine needs a refit RL model)")
    if check and law.get("excite") != region.excite().tolist():  # the excitation is the region's (OVER × cert()), not
        # the shield's box: SP2_SHRINK keeps the law (editing SHRINK_A in region.py changes the fit's code, so not that)
        raise RuntimeError(f"{path.name} was fitted under excitation {law.get('excite')}, this region's is "
                           f"{region.excite().tolist()} (rl/region.py excite): run `uv run python -m rl.fit`")
    return law


def save(law: dict, path: Path = LAW) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(law, indent=1) + "\n")
