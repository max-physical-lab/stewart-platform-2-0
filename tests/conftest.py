"""Fixtures for tests that need the built assets (`npm run build`) or node."""

import functools
import json
import os
import shutil
import struct
import subprocess
import sys
from typing import Any

# One BLAS summation order on every machine, set before numpy loads (a multithreaded BLAS sums in an order
# that depends on the thread count). NUMBA_NUM_THREADS stays as it is: no kernel here is prange-parallel.
for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
    os.environ[_v] = "1"
import time

_PROCESS_T0 = (
    time.time()
)  # the run's clock starts here, before the imports below: a pytest run's startup is part of its time
from pathlib import Path

import numpy as np
import pytest

from core import paths

if os.environ.get("SP2_ASSETS_DIR"):  # tools/lint.sh: before any module below derives a path from the assets directory
    paths.ASSETS = Path(os.environ["SP2_ASSETS_DIR"])

from tests import allowance
from tests.built import _built, missing_note, model_path
from tools import estimate  # the time estimates (tools/estimate.py): a line per pytest run, the run recorded

ROOT = Path(__file__).resolve().parent.parent
_EST: dict[str, float] = {}


def pytest_report_header(config):
    """The estimate for this run, before it starts. Under tools/stages.py the stage already printed it: nothing here."""
    if os.environ.get("SP2_STAGED"):
        return None
    return estimate.pytest_header(list(config.invocation_params.args))


def pytest_sessionstart(session) -> None:
    _EST["t0"] = _PROCESS_T0


def pytest_sessionfinish(session, exitstatus) -> None:
    """The run's wall time into the history. A stage's run is recorded by the stage (SP2_STAGED), so it is never counted twice."""
    if (
        not os.environ.get("SP2_STAGED") and "t0" in _EST and not hasattr(session.config, "workerinput")
    ):  # an xdist worker is not the run: the controller records it once (#317)
        estimate.pytest_finished(list(session.config.invocation_params.args), _EST["t0"], int(exitstatus))


def _uses(args: list[str], module: str) -> bool:
    """Whether the run's test files import `module` (any directory or node id outside a file: yes)."""
    from source.closure import imports, relative

    files = [Path(a.split("::")[0]) for a in args]
    if not files or not all(f.suffix == ".py" and f.is_file() and f.resolve().is_relative_to(ROOT) for f in files):
        return True
    return module in imports([relative(f) for f in files])


FDS = 1024  # the soft open-file limit a test process runs under (CPython's own suite: libregrtest adjust_rlimit_nofile, a common Linux default)


def _raise_fd_limit() -> None:
    """macOS gives a process 256 open files (felix's launchd maxfiles): one process running the whole gate (servers, ptys, emulators'
    pipes, event loops) ran out at 89% (2026-11-30, Errno 24). Raised to FDS within the hard limit, never lowered; children inherit it."""
    import resource

    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    want = FDS if hard == resource.RLIM_INFINITY else min(FDS, hard)
    if soft != resource.RLIM_INFINITY and soft < want:
        resource.setrlimit(resource.RLIMIT_NOFILE, (want, hard))


def _isolate_state(config) -> None:
    """The run's state dir (core/paths.py state_dir: calibration, last pose, tapes, runs, outputs) is a fresh empty directory, removed at the
    end: never a checkout's design/out nor a machine's state. Each xdist worker takes a directory of its own inside it (`_worker_state`):
    two workers' sessions sharing one whole-turn reference held each other's Enable (turn_doubt: no last_q). A stale
    calibration file in oscar's checkout state dir (a bench copy from 11-30) was read as the session's calibration and failed
    test_real_camera_fault_emu in the full suite, where felix's clean snapshot passed. A test that needs its own sets SP2_STATE_DIR itself.
    The product cache (source/kept.py) is inside it too: a test's fake ball lags were kept in the machine's cache under the real key."""
    import tempfile

    state = tempfile.mkdtemp(prefix="sp2-test-state-")
    os.environ["SP2_STATE_DIR"] = state
    os.environ["SP2_PRODUCT_CACHE"] = os.path.join(state, "products")
    config.add_cleanup(lambda: shutil.rmtree(state, ignore_errors=True))


def _worker_state(worker: str) -> None:
    """An xdist worker's own state dir, inside the run's (inherited from the controller, removed with it)."""
    state = os.path.join(os.environ["SP2_STATE_DIR"], worker)
    os.makedirs(state, exist_ok=True)
    os.environ["SP2_STATE_DIR"] = state


def pytest_configure(config) -> None:
    """The open-file limit raised (_raise_fd_limit), in every process. The plant's numba kernels compiled once, here, before any xdist
    worker starts (each then reads the cache): a cold compile inside a timed test (a server's first steps) is a minute on a loaded
    felix. Only when the run imports the plant and these sources were never warmed on this machine
    (the cache is shared by every checkout, source/jitdir.py): warm() on a warm cache still built a
    plant (13 s at load 40) on every pytest call."""
    _raise_fd_limit()
    config.pluginmanager.register(allowance, "allowance")  # every skip or xfail is declared (tests/allowance.py)
    if hasattr(config, "workerinput"):
        _worker_state(config.workerinput["workerid"])
    else:  # the controller, or a run without workers
        _isolate_state(config)
        from tests.kernwarm import ensure, ensure_hub

        if _uses(config.args, "plant/plant.py"):
            ensure()
        if _uses(config.args, "tests/realws.py"):  # (the tests that open a hub on the emulator)
            ensure_hub()


@pytest.fixture(scope="module")
def js_meshes():
    """A JS-parity module's decisions at the JS's mesh margin (tests/jsfixture.py js_meshes):
    `pytestmark = pytest.mark.usefixtures("js_meshes")`."""
    from tests import jsfixture

    yield from jsfixture.js_meshes()


@pytest.fixture(scope="module")
def single_rate():
    """Plants built with MuJoCo at every DT (SP2_MACRO=1, read by plant/plant.py macro_steps when a plant is made): a module comparing the kernel with
    the Python plant (fast=False) bit for bit, or pinned to such a trajectory's digest
    (`pytestmark = pytest.mark.usefixtures("single_rate")`); the multi-rate plant is tests/test_multirate.py's."""
    with pytest.MonkeyPatch.context() as mp:  # module scope: before the module's own plant fixtures
        mp.setenv("SP2_MACRO", "1")
        yield


PATIENT_HANG_S = 3600.0  # wall s: longer than any pause a lane gives a job


@pytest.fixture
def patient_emulator(monkeypatch):
    """The emulated link waits for its emulator through a pause: the stopped-emulator bounds (host/base/clock.py EMU_HANG, HOLD_MAX: past them
    the link is judged lost) are lifted for the test, so a SIGSTOP of the whole process tree (jobdesk's memory guard stops a job for 30 s
    and more) holds the link clock, as the cap does for a short one, and the test resumes where it stopped (#411). A test that kills the emulator
    and waits for the loss, or one of a stop past the bound (tests/test_emu_stall.py), does not use it."""
    from host.base import clock

    for mod in (clock,):
        monkeypatch.setattr(mod, "EMU_HANG", PATIENT_HANG_S)
        monkeypatch.setattr(mod, "HOLD_MAX", PATIENT_HANG_S)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    rep = yield
    setattr(item, f"rep_{rep.when}", rep)
    return rep


def pytest_terminal_summary(terminalreporter, exitstatus) -> None:
    """A fresh checkout has no web/assets: a failed run then names them and the command, after the FileNotFoundErrors and timeouts."""
    if exitstatus and (note := missing_note()):
        terminalreporter.write_sep("=", "missing build products", red=True)
        terminalreporter.write_line(note)


@pytest.fixture(autouse=True)
def _no_lane_left_running(request):
    """A tests/test_lane*.py test's local lane (jobs, waiters, guard, watchdog: every command names its tmp_path) is reaped at teardown,
    stopped ones too (tests/lane_harness.py reap): a failed test otherwise leaves them for good."""
    lane = request.module.__name__.rpartition(".")[2].startswith("test_lane") and "tmp_path" in request.fixturenames
    tmp = (
        request.getfixturevalue("tmp_path") if lane else None
    )  # before the yield: tmp_path is torn down before this autouse fixture
    yield
    if tmp is not None:
        from tests.lane_harness import reap

        reap(tmp)


@pytest.hookimpl(optionalhook=True)  # pytest-xdist's: absent without the dev group
def pytest_xdist_auto_num_workers(config) -> int:
    """`-n auto` (npm test): the cores idle now (space/cores.py); one is no
    workers at all, the suite in this process."""
    from space.cores import workers

    n = workers()
    return n if n > 1 else 0


def _spawned() -> dict[int, Any]:
    """The multiprocessing children this process has alive (host/base/worker.py Worker, core/procpool.py pools), by pid."""
    import multiprocessing

    return {p.pid: p for p in multiprocessing.active_children() if p.pid is not None}


@pytest.fixture(autouse=True, scope="module")
def _no_child_left_running():
    """A module ends every child it made (#402). A Worker or pool that a session or twin built and nobody closed idles in
    `time_sleep` until the xdist worker exits: 66 children and 3.1 GB on felix mid-suite. The children alive when the module starts
    are not its; any other is ended here after its fixtures are closed, and fails the module that
    left it. (A module, not a test: a module-scoped fixture's Worker starts a new child after the one a test killed, and that child is
    closed with the fixture.)"""
    before = set(_spawned())
    yield
    from host.served import (
        runfiles,
    )  # the run-files child a save of this module started (host/served/runfiles.py: ends IDLE_S after its last word)

    runfiles.close_runfiles()
    deadline = time.monotonic() + 5  # a close may still be reaping it

    def left() -> list:
        return [p for pid, p in _spawned().items() if pid not in before]

    while left() and time.monotonic() < deadline:
        time.sleep(0.05)
    mine = left()
    for p in mine:
        p.terminate()
    for p in mine:
        p.join(5)
    assert not mine, (
        f"{len(mine)} child process(es) left running: {', '.join(sorted(p.name for p in mine))} (close the session, twin or Worker the module built)"
    )


@pytest.fixture(autouse=True, scope="session")
def _a_launched_daemon_is_built():
    """A session that launches sp2-daemon gets a current one, built if missing or stale (tests/rtstub.py BuildingEnv, #1332)."""
    from host.session import machsel
    from tests import rtstub

    mp = pytest.MonkeyPatch()
    mp.setattr(machsel, "rtenv", rtstub.BuildingEnv())
    yield
    mp.undo()


@pytest.fixture(autouse=True, scope="session")
def _no_emulator_left_running():
    """An emulator process launch() started (host/emu/process.py) is closed by its test; one never closed idles on a core and eats
    CPU after the run (12-01: 2 h). Ended here: only the children this session launched, found in process.py's own registry."""
    yield
    proc = sys.modules.get("host.emu.process")  # not imported: no emulator was started
    if proc is not None:
        n = proc.reap_children()
        assert not n, f"{n} emulator process(es) left running: close the EmuProcess (EmuProcess.close()) in its test"


@pytest.fixture
def real_start_check_off(monkeypatch):
    """Opt-out for a test whose subject is not the runner gate: it opens a REAL machine to judge something else, and
    machsel.require_rtcore (which asks the rtclient env afresh whether a runnable daemon exists, #1346 A2, #1429, #1456) would
    refuse that open for a reason the test is not about. Named and per test, so a new hub test cannot bypass the check unseen.
    tests/test_real_start_runner.py and tests/test_relink_rtcore_gate.py run the real check."""
    from host.session import machsel

    monkeypatch.setattr(machsel, "require_rtcore", lambda: None)


@pytest.fixture(scope="session")
def golf_offset_run() -> dict:
    """evals.record.record('golf', 'offset'): ~3 s of simulation, read by several modules (never changed by them)."""
    from evals.record import record

    return record("golf", "offset")


def cold_clocks(seed: int = 3) -> list[tuple[float, float]]:
    """Six drives' (period, phase) clocks, a seeded draw: the firmware tests' plant (ABS0 is theirs)."""
    rng = np.random.default_rng(seed)
    return [(0.995e-3 * (1 + rng.uniform(-0.005, 0.005)), rng.uniform(0, 0.995e-3)) for _ in range(6)]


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
def cad_parts() -> list:
    """The CAD model's parts (twin/model.py load_model, ~17 s): loaded once per session for every module that reads them (#498)."""
    from twin.model import load_model

    return load_model()


@pytest.fixture(scope="session")
def cad_catalog(cad_parts) -> dict:
    """build_catalog(cad_parts) (~27 s): once per session. Read-only: twin/drive.py install and twin/extension.py seat_hub edit a catalog in
    place, so a test that installs a part takes copy.deepcopy(cad_catalog) first (#498)."""
    from twin.catalog import build_catalog

    return build_catalog(cad_parts)


@pytest.fixture(scope="session")
def mjcf_path() -> Path:
    return model_path()


@pytest.fixture(scope="session")
def platform_ik(rig_json):
    """The host's IK (space/tracked_platform.py, the only one: no IK in the browser),
    as the tests read it: poses -> {homeQ, solved: [{pose, ok, legs,
    crankDeg, Tp, plate, q, bodies}]}, each pose from pose 0 (as a user
    commands it); transforms {R: row-major 9, t} mm, bodies[leg][k] the chain
    body k (crank … mount) on its forward chain."""
    from space.tracked_platform import Platform

    P = Platform(rig_json)
    T = lambda R, t: {"R": np.asarray(R).reshape(9).tolist(), "t": np.asarray(t).tolist()}

    def run(poses: list) -> dict:
        solved = []
        for pose in poses:
            P.reset()
            r = P.solve(pose)
            R, t = r.bodies
            solved.append(
                {
                    "pose": list(pose),
                    "ok": bool(r.ok),
                    "legs": r.legs_ok.tolist(),
                    "crankDeg": r.crank_deg.tolist(),
                    "Tp": T(*r.Tp),
                    "plate": T(*r.plate),
                    "q": r.q.tolist(),
                    "bodies": [[T(R[i, k], t[i, k]) for k in range(6)] for i in range(6)],
                }
            )
        return {"homeQ": P.home_q.tolist(), "solved": solved}

    return run


@pytest.fixture(scope="session")
def glb_vertices() -> dict:
    """The viewer's meshes (model GLB): part id -> (n, 3) vertices, CAD mm."""
    data = _built("model.glb").read_bytes()
    _, _, length = struct.unpack_from("<4sII", data, 0)
    off, chunks = 12, {}
    while off < length:
        n, kind = struct.unpack_from("<I4s", data, off)
        chunks[kind] = data[off + 8 : off + 8 + n]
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


FELIX_SSH = os.environ.get(
    "SP2_FELIX_SSH", "chenliangyu@100.118.39.104"
)  # felix's tailnet address (docs/entrypoints.md)


@functools.cache
def _host_has(kind: str) -> str | None:
    """The reason this host lacks the capability `kind`, or None when it has it (a cached probe: one per run)."""
    if kind == "macos":
        return None if sys.platform == "darwin" else f"this host is {sys.platform}, not darwin"
    if kind not in ("ssh", "felix"):
        raise ValueError(f"needs_host: unknown capability {kind!r} (macos, ssh, felix)")
    if shutil.which("ssh") is None or not (Path.home() / ".ssh" / "id_ed25519").exists():
        return "no ssh client or no ~/.ssh/id_ed25519"
    if kind == "ssh":
        return None
    probe = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=3", FELIX_SSH, "true"], capture_output=True
    )
    return None if probe.returncode == 0 else f"felix does not answer over ssh ({FELIX_SSH})"


def pytest_collection_modifyitems(items):
    """The slow tier (`jobdesk test`/`npm test`: -m 'not timing', tools/test-one.sh, #1740) gets an hour per test unless it names its own; every other test pyproject's `timeout`. A test marked
    `needs_host(kind, why)` runs only where the host has `kind` (macos, ssh, felix); elsewhere it is skipped with the missing capability named."""
    for item in items:
        if item.get_closest_marker("slow") and not item.get_closest_marker("timeout"):
            item.add_marker(pytest.mark.timeout(3600))
        for mark in item.iter_markers("needs_host"):
            kind = mark.args[0]
            why = _host_has(kind)
            if why is not None:
                detail = f" ({mark.args[1]})" if len(mark.args) > 1 else ""
                item.add_marker(pytest.mark.skip(reason=f"needs the {kind} host capability{detail}: {why}"))
                break
