"""Fixtures for tests that need the built assets (`npm run build`) or node."""

import json
import os
import struct

# One BLAS summation order on every machine, set before numpy loads (a multithreaded BLAS sums in an order
# that depends on the thread count). NUMBA_NUM_THREADS stays as it is: no kernel here is prange-parallel.
for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
    os.environ[_v] = "1"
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
        from balance.warm import ensure
        if _uses_plant(config.args):
            ensure()


@pytest.fixture(scope="module")
def js_meshes():
    """A JS-parity module's decisions at the JS's mesh margin (tests/jsfixture.py js_meshes):
    `pytestmark = pytest.mark.usefixtures("js_meshes")`."""
    from tests import jsfixture  # noqa: PLC0415
    yield from jsfixture.js_meshes()


@pytest.fixture(scope="module")
def single_rate():
    """Plants built with MuJoCo at every DT (balance/plant.py MACRO 1): a module comparing the kernel with
    the Python plant (fast=False) bit for bit, or pinned to such a trajectory's digest
    (`pytestmark = pytest.mark.usefixtures("single_rate")`); the multi-rate plant is tests/test_multirate.py's."""
    from balance import plant  # noqa: PLC0415
    with pytest.MonkeyPatch.context() as mp:  # module scope: before the module's own plant fixtures
        mp.setattr(plant, "MACRO", 1)
        yield


@pytest.fixture
def frozen_servo():
    """(params, fixed) of the servo the JS ran on, read by the code under test for this test only
    (tests/jsfixture.py frozen_servo): a JS-parity test lists it, a refit of servo.json leaves it alone."""
    from tests import jsfixture  # noqa: PLC0415
    with jsfixture.frozen_servo() as servo:
        yield servo


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    rep = yield
    setattr(item, f"rep_{rep.when}", rep)
    return rep


@pytest.fixture(autouse=True)
def _no_batch_scheduler_survives(request):
    """A `cloud-batch.sh run` that a test started (tests/batch_driver.py Run) does not outlive it: five of them once polled for hours as
    orphans after failed tests. A scheduler still alive at teardown is killed with its whole tree, and a test that PASSED while leaving one
    fails (it forgot to end it); a failed test is already reported, the kill is only cleanup."""
    yield
    import sys  # noqa: PLC0415
    drv = sys.modules.get("batch_driver")
    left = drv.reap() if drv else []
    rep = getattr(request.node, "rep_call", None)
    assert not left or (rep is not None and rep.failed), f"the test left cloud-batch scheduler(s) running (killed): pids {left}"


STALE = "STALE-SKIP"


def skip_stale(why: str) -> None:
    """Skip a check whose inputs moved on from what it was written against (a JS-parity fixture after a CAD
    change, motion_space.json after a geometry change), loudly: the run's summary lists it and SP2_STRICT_SKIPS=1
    (tools/felix-test.sh) fails the run. A plain skip is one count among the dots; this one is never missed."""
    pytest.skip(f"{STALE}: {why}")


def _stale(reporter) -> list:
    return [r for r in reporter.stats.get("skipped", []) if STALE in str(r.longrepr)]


def pytest_terminal_summary(terminalreporter) -> None:
    if lost := _stale(terminalreporter):
        terminalreporter.section("checks NOT RUN (skipped on stale inputs)", sep="!", red=True, bold=True)
        for r in lost:
            terminalreporter.write_line(f"{r.nodeid}: {str(r.longrepr[-1]).split(STALE + ': ', 1)[-1]}", red=True)


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session, exitstatus) -> None:
    """SP2_STRICT_SKIPS=1: a run with a stale-skipped check fails (the controller's verdict, not a worker's)."""
    if os.environ.get("SP2_STRICT_SKIPS") and not hasattr(session.config, "workerinput") and exitstatus == 0:
        if _stale(session.config.pluginmanager.get_plugin("terminalreporter")):
            session.exitstatus = pytest.ExitCode.TESTS_FAILED


@pytest.hookimpl(optionalhook=True)  # pytest-xdist's: absent without the dev group
def pytest_xdist_auto_num_workers(config) -> int:
    """`-n auto` (npm test): the cores idle now (space/cores.py); one is no
    workers at all, the suite in this process."""
    from space.cores import workers
    n = workers()
    return n if n > 1 else 0


@pytest.fixture(autouse=True)
def _no_session_left_running(monkeypatch):
    """A live session (host/live.py) a test started is stopped by its end: one
    left running steps a plant under every later test (balance/stepcost.py
    counts every thread's steps). Fails the test that left it. (The thread holds its Live
    weakly, host/clock.py thread: the sessions are found by watching Live.__init__.)"""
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
    while (left := [t for t in threading.enumerate() if t.name == "live"]) and time.monotonic() < deadline:
        time.sleep(0.05)
    for ref in made:  # stopped here, or every later test fails with this one
        if (live := ref()) is not None and live.thread.is_alive():
            live._stop.set()
    assert not left, f"{len(left)} live session thread(s) left running"


def _walls() -> list:
    """The wall's child processes (host/wallgate.py: a background session's, one per Safety) still alive."""
    import multiprocessing  # noqa: PLC0415
    return [p for p in multiprocessing.active_children() if p.name == "wall"]


@pytest.fixture(autouse=True, scope="module")
def _no_wall_left_running():
    """A background session or WallGate a module made is stopped by the module's end (Live.stop(), WallGate.close()):
    a child left behind idles on a core until the run ends. Ended here, and fails the module that left it."""
    yield
    deadline = time.monotonic() + 5  # a close may still be reaping it
    while (left := _walls()) and time.monotonic() < deadline:
        time.sleep(0.05)
    for p in left:
        p.terminate()
    assert not left, f"{len(left)} 'wall' process(es) left running: stop the sessions (the `stopping` fixture)"


@pytest.fixture
def stopping():
    """stopping(live) -> live, stopped at the test's end, passing or not: its thread, the wall's child, the walk."""
    made = []
    yield lambda live: made.append(live) or live
    for live in made:
        live.stop()


@pytest.fixture(scope="session")
def collapse_file(rig_json, tmp_path_factory) -> Path:
    """The machine let go at YAW and enabled where it fell (tests/session.py collapse), built once per run and
    written (host/snapshot.py): the 4-8 s of simulated time every test starting there used to spend."""
    from tests import session  # noqa: PLC0415
    path = tmp_path_factory.mktemp("collapse") / "collapsed.pkl"
    session.collapse(rig_json, path)
    return path


@pytest.fixture
def collapsed(rig_json, collapse_file):
    """collapsed(out=None, **Live kwargs) -> a session on from the collapse, bit for bit; stopped at the test's end."""
    from tests import session  # noqa: PLC0415
    made = []

    def make(out=None, **kw):
        made.append(live := session.restored(rig_json, collapse_file, out, **kw))
        return live
    yield make
    for live in made:
        live.stop()


@pytest.fixture(scope="session")
def golf_offset_run() -> dict:
    """host.record.record('golf', 'offset'): ~3 s of simulation, read by several modules (never changed by them)."""
    from host.record import record  # noqa: PLC0415
    return record("golf", "offset")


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
