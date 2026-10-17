"""Fixtures for tests that need the built assets (`npm run build`) or node."""

import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "web" / "assets"


def _built(name: str, by: str = "npm run build") -> Path:
    path = ASSETS / name
    if not path.exists():
        pytest.fail(f"{path} missing: run `{by}` first")
    return path


@pytest.fixture(scope="session")
def joint_limits_json() -> dict:
    return json.loads(_built("joint_limits.json", "npm run limits").read_text())


@pytest.fixture(scope="session")
def motion_space_json() -> dict:
    return json.loads(_built("motion_space.json", "npm run space").read_text())


@pytest.fixture(scope="session")
def rig_json() -> dict:
    return json.loads(_built("rig.json").read_text())


@pytest.fixture(scope="session")
def catalog_json() -> dict:
    return json.loads(_built("catalog.json").read_text())


@pytest.fixture(scope="session")
def mjcf_path() -> Path:
    return _built("stewart.xml")


@pytest.fixture(scope="session")
def web_ik():
    """web/kin IK (the viewer's solver) via node: poses -> {homeQ, solved}."""
    def run(poses: list) -> dict:
        out = subprocess.run(["node", str(ROOT / "tests" / "ik_poses.mjs"),
                              str(_built("rig.json")), json.dumps(poses)],
                             capture_output=True, text=True)
        if out.returncode:
            raise RuntimeError(f"tests/ik_poses.mjs failed:\n{out.stderr}")
        return json.loads(out.stdout)
    return run
