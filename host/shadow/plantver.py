"""The plant the shadow and the sim hub simulate: nominal, or calibrated from the calibration store's servo fit (docs/unify-plan/13 A8,
P2.10). The choice is an env var (SP2_SHADOW_PLANT for the shadow, SP2_SIM_PLANT for the sim hub; default nominal). A calibrated
plant is named by its version (a sha of the fitted drive and inertia), which the hello carries and a floor records: a floor measured
on one plant is stale on another (05 §8.5).

Pure except `fit_from_calibration`, which reads the calibration file (host/applied.py) and refuses when the servo was not fitted."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

NOMINAL = "nominal"
CALIBRATED = "calibrated"


def fit_from_calibration(choice: str, path=None) -> dict | None:
    """None for nominal; for calibrated the store's servo fit as {"rev", "servo", "j0"}. ValueError when it is not fitted."""
    if choice == NOMINAL:
        return None
    if choice != CALIBRATED:
        raise ValueError(f"plant {choice!r}: one of {NOMINAL}, {CALIBRATED}")
    from host import paths  # noqa: PLC0415 (the calibration file's place)
    from host.applied import Applied  # noqa: PLC0415
    from host.calstore import CalStore  # noqa: PLC0415

    path = Path(paths.calibration_path() if path is None else path)
    ap = Applied.load(path)
    if ap.servo is None:
        raise ValueError(f"calibrated plant: no fitted servo in {path} (the servo step is not done): run `ident.bringup` first")
    rev = int((CalStore(path).read() or {}).get("rev", 0))
    return {"rev": rev, "servo": dict(ap.servo), "j0": ap.j0}


def plant(ball, fit: dict | None, **kw):
    """The sim hub's plant (host/live.py): nominal for fit None, else Plant with the calibration's servo fit and inertia."""
    from balance.plant import Plant  # noqa: PLC0415 (MuJoCo: the sim hub's machine, not this module's import)
    from balance.whatif import set_j0  # noqa: PLC0415

    if fit is None:
        return Plant(ball, **kw)
    p = Plant(ball, servo=fit["servo"], **kw)
    if fit["j0"] is not None:
        set_j0(p, fit["j0"])
    return p


def version(fit: dict | None) -> str:
    """The plant's version: `nominal`, or `calibrated:<sha16>` of the fitted drive and inertia (not the rev: a rev that moves no
    servo number does not make a new plant)."""
    if fit is None:
        return NOMINAL
    doc = json.dumps({"servo": fit["servo"], "j0": fit["j0"]}, sort_keys=True, separators=(",", ":"))
    return f"{CALIBRATED}:{hashlib.sha256(doc.encode()).hexdigest()[:16]}"


def hello(fit: dict | None) -> dict | None:
    """The hello's `calibratedSim`: {rev, servo_sha} for a calibrated plant, null for the nominal one."""
    if fit is None:
        return None
    return {"rev": fit["rev"], "servo_sha": version(fit).split(":", 1)[1]}


def floor_stale(floor: dict | None, fit: dict | None) -> bool:
    """A floor is stale when it was measured on another plant (or there is none): its `plant` must be this plant's version."""
    return floor is None or floor.get("plant") != version(fit)
