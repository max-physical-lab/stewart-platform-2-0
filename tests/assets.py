"""Helpers for tests that need the built assets (`npm run build`) or node."""

import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "web" / "assets"


def built(name: str) -> Path:
    path = ASSETS / name
    if not path.exists():
        pytest.fail(f"{path} missing: run `npm run build` first")
    return path


def web_ik(poses: list) -> dict:
    """web/kin IK (the viewer's solver) via node: {homeQ, solved: [...]}."""
    out = subprocess.run(["node", str(ROOT / "tests" / "ik_poses.mjs"), str(built("rig.json")),
                          json.dumps(poses)], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)
