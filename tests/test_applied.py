"""host/rules/applied.py: the host applies only what a step fitted, and the board's model as the calibration store has it."""

import json
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pytest

from hw.ball import BENCH
from hw.camera import Camera
from host.rules.applied import TAU_NOMINAL, Applied
from host.cal import boardstore as BS
from host.cal.boardfit import BoardCal
from host.cal.calfile import STEPS, CalFile
from tests.calkit import ok
from vision.intrinsics import Intrinsics, to_model
from host.sense.marker import BOARD
from vision.target import Target

ROOT = Path(__file__).resolve().parent.parent
SECTIONS = {
    "zero": {"zero": [0.02] * 6, "zero_cov": np.eye(6).tolist()},
    "servo": {"servo": {"kp": 100.0, "kv": 2.0, "td": 0.004, "j0": 3e-5}},
    "latency": {"latency": {"tau": 0.024, "tau_use": 0.023}},
    "camera": {"camera": {"delta": [1.0, 0, 0, 0, 0.5, 0, 0.001, 2.0, -1.0], "noise_px": 0.4}},
}


def make(tmp_path, upto: str, name: str | None = None) -> Path:
    """A calibration file whose steps up to `upto` passed, with their sections (host/cal/calfile.py: the run's order)."""
    path = tmp_path / f"{name or upto}.json"
    f = CalFile(path, "sim")
    for s in STEPS[: STEPS.index(upto) + 1]:
        f.record(s, ok(sections=SECTIONS.get(s, {})), "sim")
    return path


def with_board(path: Path, model: dict, lens: dict, baseline: str = "done") -> None:
    """Adds a board model fitted through `lens` (what skipwatch's baseline writes into the store)."""
    doc = json.loads(path.read_text())
    doc["board"] = {"model": model}
    doc["lens"] = lens
    doc["steps"]["baseline"] = {"status": baseline}
    path.write_text(json.dumps(doc))


def test_only_done_steps_are_applied(tmp_path):
    ap = Applied.load(make(tmp_path, "servo"))
    assert ap.servo == {"kp": 100.0, "kv": 2.0, "td": 0.004} and ap.j0 == 3e-5
    assert ap.zero is not None and np.allclose(ap.zero, 0.02)  # the zero step is done, so its zero is applied
    assert ap.cam_delta is None and ap.tau is None and ap.noise_px is None
    assert "camera pose, focal scale, principal point" in ap.placeholders()


def test_the_zero_is_applied_only_once_its_step_is_done(tmp_path):
    assert Applied.load(make(tmp_path, "homing")).zero is None
    ap = Applied.load(make(tmp_path, "zero"))
    assert ap.zero is not None and np.allclose(ap.zero, 0.02)


def test_kf_noise_comes_from_the_camera_step(tmp_path, rig_json):
    cam0 = Camera(rig_json)
    bare = Applied.load(make(tmp_path, "servo"))
    assert bare.kf_noise(cam0) is None  # nothing fitted: the caller's own
    ap = Applied.load(make(tmp_path, "camera"))
    assert ap.tau == 0.023  # latency's tau_use
    kf = ap.kf_noise(cam0)
    dist = np.linalg.norm(cam0.eye - (cam0.center + np.array([0.0, 0.0, cam0.plate_top])))
    assert kf is not None and abs(kf.meas_mm - 0.4 * dist / cam0.f) < 1e-12


@pytest.mark.parametrize("stored", ["tracked", "other"])
def test_real_camera_from_board_model_and_lens(tmp_path, rig_json, stored):
    cam0 = Camera(rig_json)
    K = cam0.K
    intr = Intrinsics(K, np.zeros(5), (cam0.w, cam0.h), 0.2, 40, True)
    model = {
        "cam": [0.6, -0.4, 0.3, 0.05, -0.02, 0.01],
        "board": [0.4, -0.3, 0.6, 0.002],
        "rod_mm": [0.1] * 6,
        "rms_px": 0.5,
        "stills": 38,
        "basis": {"rev": 1},
        "twin_suspect": False,
        "stale": None,  # a board fit's camera: off its CAD place
        "target": asdict(BOARD if stored == "tracked" else Target(surface="under")),
    }  # other: an old board's model (boardstore.mounted: the camera kept, the board the mounted one)
    path = make(tmp_path, "camera")
    with_board(path, model, intr.to_json())
    ap = Applied.load(path)
    assert ap.model is not None
    m = BS.mounted(
        json.loads(path.read_text())["board"]["model"]
    )  # the board the camera sees: the store's, or the mounted one (applied's rule)
    want = BoardCal.of_baseline(
        m["cam"], m["board"], m["rms_px"], m["stills"], m.get("target"), intr.through_cover
    ).camera(cam0)
    got = ap.camera(cam0)
    for pt in (np.array([0.0, 0.0, 500.0]), np.array([30.0, -20.0, 480.0])):
        assert np.allclose(got.project(pt, np.eye(3)), want.project(pt, np.eye(3)), rtol=0, atol=1e-9)
    assert (got.f, got.cover_t, got.plate_t) == (want.f, want.cover_t, want.plate_t)
    assert (
        got.plate_t == cam0.plate_t
    )  # (the mounted board lies on the plate's top: its slab is in the light path, boardfit.lens)
    px = np.array([[100.0, 200.0], [600.0, 480.0]])
    assert np.allclose(ap.pixel_map(cam0)(px), to_model(intr, px, cam0))


def test_stale_or_twin_model_falls_back_to_nominal_with_placeholder(tmp_path, rig_json):
    cam0 = Camera(rig_json)
    intr = Intrinsics(np.eye(3) * 650.0, np.zeros(5), (1280, 960), 0.2, 40, True)
    base = {
        "cam": [0.6, -0.4, 0.3, 0.05, -0.02, 0.01],
        "board": [0.4, -0.3, 0.6, 0.002],
        "rod_mm": [0.1] * 6,
        "rms_px": 0.5,
        "stills": 38,
        "basis": {"rev": 1},
        "twin_suspect": False,
        "stale": None,
    }
    for i, change in enumerate(({"stale": "selfcal@rev 3"}, {"twin_suspect": True})):
        path = make(tmp_path, "servo", f"case{i}")
        with_board(path, {**base, **change}, intr.to_json())
        ap = Applied.load(path)
        assert ap.model is None and ap.camera(cam0) is cam0
        assert "camera pose, focal scale, principal point" in ap.placeholders()
    path = make(tmp_path, "servo", "unbaselined")
    with_board(path, base, intr.to_json(), baseline="imported")
    assert Applied.load(path).model is None


def test_module_imports_without_mujoco():
    code = (
        "import sys; sys.path.insert(0, %r)\nimport host.rules.applied\nprint(sorted(m for m in ('mujoco', 'coal') if m in sys.modules))"
        % str(ROOT)
    )
    r = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stderr[-800:]
    assert r.stdout.strip() == "[]", r.stdout


def test_a_flat_calibration_applies_nothing(tmp_path):
    """A flat file (legmap, sign, zero: host/cal/calib.py's; no bring-up steps, no `kind`) applies nothing (an all-zero `zero` is none): the real hub starts on it."""
    p = tmp_path / "calibration.json"
    p.write_text(
        json.dumps({"version": 1, "legmap": [1, 2, 3, 4, 5, 6], "sign": [1] * 6, "turns": [0] * 6, "zero": [0.0] * 6})
    )
    assert Applied.load(p) == Applied()


def test_a_flat_calibration_applies_the_zero_the_real_hub_trims_by(tmp_path):
    """REAL's zero is the vision zero's record in the hubs' flat store (no bring-up steps): Applied.zero is that, and the placeholder is gone."""
    p = tmp_path / "calibration.json"
    z = [0.01, -0.02, 0.0, 0.003, 0.0, -0.1]
    p.write_text(json.dumps({"version": 1, "legmap": [1, 2, 3, 4, 5, 6], "sign": [1] * 6, "turns": [0] * 6, "zero": z}))
    ap = Applied.load(p)
    assert ap.zero is not None and np.allclose(ap.zero, z) and "encoder zero error" not in ap.placeholders()
    p.write_text(
        json.dumps({"version": 1, "zero": [0.0, "x"]})
    )  # not a zero (a short or non-numeric list): nothing applied
    assert Applied.load(p).zero is None


def test_a_flat_calibration_applies_its_boards_camera_and_lens(tmp_path, rig_json):
    """The hubs' store has no steps: Balance still sees with the board-fitted camera (REAL's is 240° off the CAD's about its axis)."""
    cam0 = Camera(rig_json)
    lens = Intrinsics(cam0.K, np.zeros(5), (cam0.w, cam0.h), 0.2, 40, True).to_json()
    model = {
        "cam": [-0.1, -1.5, -1.0, -2.1, 3.2, -240.0],
        "board": [0.0, 0.0, -120.0, 0.0],
        "rms_px": 0.5,
        "stills": 38,
        "rod_mm": [0.0] * 6,
    }
    p = tmp_path / "calibration.json"
    p.write_text(json.dumps({"version": 1, "zero": [0.0] * 6, "board": {"model": model}, "lens": lens}))
    ap = Applied.load(p)
    pt = np.array([20.0, 10.0, cam0.center[2] + cam0.plate_top + 33.5])
    assert ap.model == model and np.hypot(*(ap.camera(cam0).project(pt, np.eye(3)) - cam0.project(pt, np.eye(3)))) > 100
    p.write_text(json.dumps({"version": 1, "board": {"model": {**model, "stale": "x"}}, "lens": lens}))
    assert Applied.load(p).model is None


def test_a_flat_store_gives_the_cameras_stamp_lag(tmp_path):
    """The hubs' store (no bring-up steps): the board stream's lag and the ball head's are two measurements, neither stands in for the other (#1056)."""
    path = tmp_path / "calibration.json"
    path.write_text(json.dumps({"latency": {"tau": 0.062, "tau_use": 0.062, "method": "vision"}}))
    ap = Applied.load(path)
    assert ap.tau == 0.062 and ap.ball_tau is None and ap.ball_latency == TAU_NOMINAL
    path.write_text(json.dumps({"latency": {"ball": {"tau": 0.021, "tau_use": 0.021, "method": "lamp"}}}))
    ap = Applied.load(path)
    assert ap.tau is None and ap.ball_latency == 0.021
    path.write_text("{}")
    assert Applied.load(path).tau is None


def test_the_hubs_and_ident_share_the_bench_ball_and_the_unmeasured_latency():
    """#816: one owner each, so a SIM run predicts the REAL one."""
    from host.rules.opening import Opening
    from ident.sim import World, world_of

    assert Opening().ball == World().ball == world_of(Applied()).ball == BENCH
    assert Applied().latency == world_of(Applied()).camera.latency == TAU_NOMINAL
    assert Applied(tau=0.0).latency == 0.0
