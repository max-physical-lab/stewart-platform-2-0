"""Fixtures for tests that need the built assets (`npm run build`) or node."""

import json
import struct
import subprocess
import threading
import time
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent


ASSETS = ROOT / "web" / "assets"


def pytest_configure(config) -> None:
    """The numba kernels compiled once, here, before any xdist worker starts (each then reads the
    cache): a cold compile inside a timed test (a server's first steps) is a minute on a loaded felix."""
    if not hasattr(config, "workerinput"):  # the controller, or a run without workers
        from balance.jitcache import warm
        warm()


@pytest.fixture(scope="module")
def js_meshes():
    """A JS-parity module's decisions at the JS's mesh margin (tests/jsfixture.py js_meshes):
    `pytestmark = pytest.mark.usefixtures("js_meshes")`."""
    from tests import jsfixture  # noqa: PLC0415
    yield from jsfixture.js_meshes()


@pytest.hookimpl(optionalhook=True)  # pytest-xdist's: absent without the dev group
def pytest_xdist_auto_num_workers(config) -> int:
    """`-n auto` (npm test): the cores idle now (space/cores.py); one is no
    workers at all, the suite in this process."""
    from space.cores import workers
    n = workers()
    return n if n > 1 else 0


@pytest.fixture(autouse=True)
def _no_session_left_running():
    """A live session (host/live.py) a test started is stopped by its end: one
    left running steps a plant under every later test (balance/stepcost.py
    counts every thread's steps). Fails the test that left it."""
    yield
    deadline = time.monotonic() + 5  # a server's shutdown may still be stopping it
    while (left := [t for t in threading.enumerate() if t.name == "live"]) and time.monotonic() < deadline:
        time.sleep(0.05)
    for t in left:  # stopped here, or every later test fails with this one (Thread._args: private, gone once it ends)
        if live := (getattr(t, "_args", None) or (None,))[0]:
            live._stop.set()
    assert not left, f"{len(left)} live session thread(s) left running"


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


@pytest.fixture(scope="session")
def glb_vertices() -> dict:
    """The viewer's meshes (model.glb): part id -> (n, 3) vertices, CAD mm."""
    data = _built("model.glb").read_bytes()
    _, _, length = struct.unpack_from("<4sII", data, 0)
    off, chunks = 12, {}
    while off < length:
        n, kind = struct.unpack_from("<I4s", data, off)
        chunks[kind] = data[off + 8:off + 8 + n]
        off += 8 + n
    gltf, blob = json.loads(chunks[b"JSON"]), chunks[b"BIN\x00"]
    out = {}
    for node in gltf["nodes"]:
        if "mesh" not in node:
            continue
        pts = []
        for prim in gltf["meshes"][node["mesh"]]["primitives"]:
            acc = gltf["accessors"][prim["attributes"]["POSITION"]]
            view = gltf["bufferViews"][acc["bufferView"]]
            assert view.get("byteStride", 12) == 12, "interleaved positions"
            at = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
            pts.append(np.frombuffer(blob, "<f4", acc["count"] * 3, at).reshape(-1, 3))
        out[node["name"]] = np.vstack(pts).astype(float)
    return out
