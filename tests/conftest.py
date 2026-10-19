"""Fixtures for tests that need the built assets (`npm run build`) or node."""

import json
import struct
import threading
import time
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent


ASSETS = ROOT / "web" / "assets"


def _uses_plant(args: list[str]) -> bool:
    """Whether the run's test files import the plant (any directory or node id outside a file: yes)."""
    from source.closure import imports, relative  # noqa: PLC0415

    files = [Path(a.split("::")[0]) for a in args]
    if not files or not all(f.suffix == ".py" and f.is_file() and f.resolve().is_relative_to(ROOT) for f in files):
        return True
    return "balance/plant.py" in imports([relative(f) for f in files])


def pytest_configure(config) -> None:
    """The plant's numba kernels compiled once, here, before any xdist worker starts (each then reads
    the cache): a cold compile inside a timed test (a server's first steps) is a minute on a loaded
    felix. Only when the run imports the plant and these sources were never warmed on this machine
    (the cache is shared by every checkout, source/jitdir.py): warm() on a warm cache still built a
    plant (13 s at load 40) on every pytest call."""
    if not hasattr(config, "workerinput"):  # the controller, or a run without workers
        from balance.jitcache import ensure
        if _uses_plant(config.args):
            ensure()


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
def _no_session_left_running(monkeypatch):
    """A live session (host/live.py) a test started is stopped by its end, its wall child process
    (host/wallgate.py) with it: a session left running steps a plant under every later test
    (balance/stepcost.py counts every thread's steps), a `wall` left holds ~0.4 GB. Fails the test
    that left one (stopping it first, so the later tests are spared); any child process left fails too."""
    import multiprocessing  # noqa: PLC0415
    import sys  # noqa: PLC0415
    import weakref  # noqa: PLC0415

    made: list = []
    if (mod := sys.modules.get("host.live")) is not None:  # a test that never imports it needs no watch
        init = mod.Live.__init__

        def tracked(self, *a, **k):
            made.append(weakref.ref(self))
            init(self, *a, **k)
        monkeypatch.setattr(mod.Live, "__init__", tracked)
    yield
    deadline = time.monotonic() + 5  # a server's shutdown may still be stopping it
    while any(t.name == "live" for t in threading.enumerate()) and time.monotonic() < deadline:
        time.sleep(0.05)
    left = [t for t in threading.enumerate() if t.name == "live"]
    for ref in made:  # stopped here, or every later test fails with this one
        if (live := ref()) is not None and (live.thread.is_alive() or (
                live.safety is not None and live.safety.wall.proc is not None)):
            live.stop()
    kids = [p for p in multiprocessing.active_children() if not p.name.startswith("worker ")]  # host/worker.py's is shared on purpose
    for p in kids:
        p.terminate()
        p.join(5)
    assert not left, f"{len(left)} live session thread(s) left running"
    assert not kids, f"child process(es) left running: {sorted({p.name for p in kids})}: stop() the Live (use the `live` fixture)"


@pytest.fixture
def make_live(rig_json):
    """`make_live(emit, **kw)`: a Live (host/live.py) on the built rig, stopped at the test's end,
    whatever it did (its wall child process and session thread with it): a test that builds one
    with `background=True` takes it from here, never `Live(...)` bare."""
    from host.live import Live  # noqa: PLC0415

    made: list = []

    def make(emit=lambda m: None, **kw):
        made.append(live := Live(rig_json, emit, **kw))
        return live
    try:
        yield make
    finally:
        for live in reversed(made):
            live.stop()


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
def platform_ik(rig_json):
    """The host's IK (space/platform.py, the only one: no IK in the browser),
    as the tests read it: poses -> {homeQ, solved: [{pose, ok, legs,
    crankDeg, Tp, plate, q, bodies}]}, each pose from pose 0 (as a user
    commands it); transforms {R: row-major 9, t} mm, bodies[leg][k] the chain
    body k (crank … mount) on its forward chain."""
    from space.platform import Platform  # noqa: PLC0415
    P = Platform(rig_json)
    T = lambda R, t: {"R": np.asarray(R).reshape(9).tolist(), "t": np.asarray(t).tolist()}  # noqa: E731

    def run(poses: list) -> dict:
        solved = []
        for pose in poses:
            P.reset()
            r = P.solve(pose)
            R, t = r.bodies
            solved.append({"pose": list(pose), "ok": bool(r.ok), "legs": r.legs_ok.tolist(),
                           "crankDeg": r.crank_deg.tolist(), "Tp": T(*r.Tp), "plate": T(*r.plate), "q": r.q.tolist(),
                           "bodies": [[T(R[i, k], t[i, k]) for k in range(6)] for i in range(6)]})
        return {"homeQ": P.home_q.tolist(), "solved": solved}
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
