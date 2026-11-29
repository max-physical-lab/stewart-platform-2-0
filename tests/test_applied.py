"""host/applied.py (P3.9): the host applies only what a step fitted, and the board's model as skipwatch.Model has it."""

import json
import subprocess
import sys
from pathlib import Path

import numpy as np

from balance.camera import Camera
from host.applied import Applied
from ident import skipwatch as SW
from ident.calfile import STEPS, CalFile, Outcome
from vision.intrinsics import Intrinsics, to_model

ROOT = Path(__file__).resolve().parent.parent
SECTIONS = {
    "level": {"zero": [0.01] * 6, "zero_cov": np.eye(6).tolist()},
    "level-final": {"zero": [0.02] * 6, "zero_cov": np.eye(6).tolist()},
    "servo": {"servo": {"kp": 100.0, "kv": 2.0, "td": 0.004, "j0": 3e-5}},
    "latency": {"latency": {"tau": 0.024, "tau_use": 0.023}},
    "camera": {"camera": {"delta": [1.0, 0, 0, 0, 0.5, 0, 0.001, 2.0, -1.0], "noise_px": 0.4}},
}


def ok(**kw) -> Outcome:
    o = Outcome(**kw)
    o.check("x", 1, "== 1", True)
    return o


def make(tmp_path, upto: str, name: str | None = None) -> Path:
    """A calibration file whose steps up to `upto` passed, with their sections (ident/calfile.py: the run's order)."""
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
    assert ap.zero is None  # level is done, but only the level-final zero is applied
    assert ap.cam_delta is None and ap.tau is None and ap.noise_px is None
    assert "camera pose, focal scale, principal point" in ap.placeholders()


def test_coarse_level_is_not_applied_as_the_zero(tmp_path):
    assert Applied.load(make(tmp_path, "level")).zero is None
    ap = Applied.load(make(tmp_path, "level-final"))
    assert ap.zero is not None and np.allclose(ap.zero, 0.02)


def test_lag_and_kf_noise_come_from_their_steps(tmp_path, rig_json):
    cam0 = Camera(rig_json)
    bare = Applied.load(make(tmp_path, "servo"))
    assert bare.lag(0.031) == 0.031 and bare.kf_noise(cam0) is None  # nothing fitted: the caller's own
    ap = Applied.load(make(tmp_path, "camera"))
    assert ap.lag(0.031) == 0.023  # latency's tau_use
    kf = ap.kf_noise(cam0)
    dist = np.linalg.norm(cam0.eye - (cam0.center + np.array([0.0, 0.0, cam0.plate_top])))
    assert kf is not None and abs(kf.meas_mm - 0.4 * dist / cam0.f) < 1e-12


def test_real_camera_from_board_model_and_lens_matches_skipwatch(tmp_path, rig_json):
    cam0 = Camera(rig_json)
    K = np.array([[cam0.f, 0, cam0.w / 2], [0, cam0.f, cam0.h / 2], [0, 0, 1]])
    intr = Intrinsics(K, np.zeros(5), (cam0.w, cam0.h), 0.2, 40, True)
    model = {"cam": [0.6, -0.4, 0.3, 0.05, -0.02, 0.01], "board": [0.4, -0.3, 0.6, 0.002], "rod_mm": [0.1] * 6, "rms_px": 0.5,
             "stills": 38, "basis": {"rev": 1}, "twin_suspect": False, "stale": None}  # a board fit's camera: off its CAD place
    path = make(tmp_path, "camera")
    with_board(path, model, intr.to_json())
    ap = Applied.load(path)
    assert ap.model is not None
    want = SW.Model.from_store(json.loads(path.read_text()), rig_json).cam
    got = ap.camera(cam0)
    for pt in (np.array([0.0, 0.0, 500.0]), np.array([30.0, -20.0, 480.0])):
        assert np.allclose(got.project(pt, np.eye(3)), want.project(pt, np.eye(3)), rtol=0, atol=1e-9)
    px = np.array([[100.0, 200.0], [600.0, 480.0]])
    assert np.allclose(ap.pixel_map(cam0)(px), to_model(intr, px, cam0))


def test_stale_or_twin_model_falls_back_to_nominal_with_placeholder(tmp_path, rig_json):
    cam0 = Camera(rig_json)
    intr = Intrinsics(np.eye(3) * 650.0, np.zeros(5), (1280, 960), 0.2, 40, True)
    base = {"cam": [0.6, -0.4, 0.3, 0.05, -0.02, 0.01], "board": [0.4, -0.3, 0.6, 0.002], "rod_mm": [0.1] * 6, "rms_px": 0.5,
            "stills": 38, "basis": {"rev": 1}, "twin_suspect": False, "stale": None}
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
    code = "import sys; sys.path.insert(0, %r)\nimport host.applied\nprint(sorted(m for m in ('mujoco', 'coal') if m in sys.modules))" % str(ROOT)
    r = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stderr[-800:]
    assert r.stdout.strip() == "[]", r.stdout


def test_a_flat_calibration_applies_nothing(tmp_path):
    """A flat file (legmap, sign, zero: host/calib.py's; no bring-up steps, no `kind`) applies nothing: the real hub starts on it."""
    p = tmp_path / "calibration.json"
    p.write_text(json.dumps({"version": 1, "legmap": [1, 2, 3, 4, 5, 6], "sign": [1] * 6, "turns": [0] * 6, "zero": [0.0] * 6,
                             "meta": {"signed_off": True}}))
    assert Applied.load(p) == Applied()
