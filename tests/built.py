"""The build products a test reads, read when a test asks (cached), not when its file is imported: a checkout without
assets then fails at the test, with what to run, instead of at collection (which takes down the whole file).
A missing product fails the test, never skips it (docs/pitfalls.md#missing-product): a skip reads green without the assertions."""

import json
from functools import cache
from pathlib import Path

import numpy as np
import pytest

from assets import assetsfresh
from space.scene import ASSETS

# The command that makes each product, named when it is missing; any other product comes from `npm run assets`.
MADE_BY = {
    "model.glb": "npm run build",
    "stewart.xml": "npm run build",
    "motion_space.json": "npm run space",
    "servo.json": "npm run servo",
    "clearance.npz": "npm run clearance",
    "joint_limits.json": "npm run limits",
    "ball_lag.json": "npm run lag",
}
# The products the freshness judge vouches for (assets/assetsfresh.py stale()): a test that loads one refuses with the judge's line when
# the built model is stale, the refusal a Plant gives (its checks: the motion space, the build, the signature; not the delivery, which
# a session judges), instead of loading the stale model.
# The rig JSON is made by the same build as the model (provenance "build": cad/hardware.json, plate_design.json ...), so the build check that refuses a
# stale model refuses a stale rig as well; the daemon reads it as --rig (tests/rtstub.py sp2_daemon_binary asks rig_path(), #1473).
JUDGED = frozenset({"stewart.xml", "motion_space.json", "rig.json"})
# The products `npm run assets` makes and tests read without going through _built() too (production code, hosts in a subprocess).
CORE = ("rig.json", "stewart.xml", "motion_space.json", "servo.json")


def missing_note() -> str | None:
    """What a failed run says when this checkout lacks a core product: the files and the command (None when all are here)."""
    gone = [name for name in CORE if not (ASSETS / name).is_file()]
    return (
        f"{ASSETS} lacks {', '.join(gone)}: run `npm run bootstrap` (takes a built copy) or `npm run assets` (builds) first: the failures above may be from this alone"
        if gone
        else None
    )


@cache
def judged(assets: Path) -> str | None:
    """The judge's refusal line for the assets in `assets` (None when they are fresh), asked once per process and directory."""
    return assetsfresh.stale(assets / "stewart.xml", delivery=False)


@cache
def delivery_refusal(assets: Path) -> str | None:
    try:
        assetsfresh.delivery_check(assets / "delivery.json")
    except RuntimeError as e:
        return str(e)
    return None


def fresh_delivery() -> None:
    """Fails the test, in seconds, with `assetsfresh.delivery_check`'s own words when the delivery measurement was made on another timing model (#972).
    Call it before `reallive.build(`: a live session on a stale delivery never comes on (the planner refuses every motion), so the test's waits run
    their full stall time (minutes) and fail without saying why. Asked once per process and directory (tests/test_live_session_fresh.py pins that every file builds its session after it)."""
    if (line := delivery_refusal(ASSETS.resolve())) is not None:
        pytest.fail(line)


def _built(name: str, by: str | None = None) -> Path:
    path = ASSETS / name
    if not path.is_file():
        pytest.fail(f"{path} missing: run `{by or MADE_BY.get(name, 'npm run assets')}` first")
    if name in JUDGED and (line := judged(ASSETS.resolve())) is not None:
        pytest.fail(line)
    return path


def rig_path() -> Path:
    """The built rig a test, or the daemon it launches (--rig), reads: fails the test with the judge's line when the built assets are stale (#1473)."""
    return _built("rig.json")


def model_path() -> Path:
    """The built stewart XML a test loads: fails the test with the judge's line when the built assets are stale."""
    return _built("stewart.xml")


def _json(name: str) -> dict:
    return json.loads(_built(name).read_text())


@cache
def rig() -> dict:
    return _json("rig.json")


def fresh_rig() -> dict:
    """A fresh copy of the built rig (its JSON) (rig() is cached and shared: a test that edits its dict gets its own here)."""
    return _json("rig.json")


@cache
def home() -> np.ndarray:
    """The motion space's home pose (mm, deg): motion_space JSON, read by space.scene.home_pose (its one reader)."""
    from space.scene import home_pose

    return home_pose()


@cache
def servo() -> tuple[dict, dict]:
    """hw/servo.py's load(): (fitted params, fixed bench values) from servo JSON (`npm run servo`)."""
    from hw.servo import load

    _built("servo.json")
    return load()


def ball_lag_path() -> Path:
    """The built ball lag product: a test that runs Balance fails at once with the command, not at its own timeout on a hub that refuses."""
    path = _built("ball_lag.json")
    try:
        assetsfresh.lag_check(path)
    except RuntimeError as e:
        pytest.fail(str(e))
    return path
