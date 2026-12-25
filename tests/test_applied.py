"""host/rules/applied.py: what the host takes from the calibration store: the zero, the board's camera and lens, the stamp lags."""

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
from host.sense.lens import Lens
from vision import synth
from vision.detect import Detector, DetectorSpec
from vision.intrinsics import Intrinsics, to_model
from host.sense.marker import BOARD
from vision.target import Target

ROOT = Path(__file__).resolve().parent.parent


def with_board(path: Path, model: dict, lens: dict) -> None:
    """A store with a board model fitted through `lens`."""
    path.write_text(json.dumps({"version": 1, "board": {"model": model}, "lens": lens}))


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
    path = tmp_path / "calibration.json"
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
    assert np.allclose(
        ap.pixel_map(cam0)(px), to_model(intr, px - 0.5, cam0)
    )  # (pixel_map takes the detector's pixel; to_model OpenCV's)


def test_a_drawn_ball_and_a_corner_at_the_same_place_read_the_same(tmp_path, rig_json):
    """#2065: the ball's pixel (the model's convention, pixel i covers [i, i+1)) and a corner's (OpenCV's, centered
    at i) at one plate point read one model pixel through their own maps."""
    cam0 = Camera(rig_json)
    K = np.array(
        [[cam0.f, 0, cam0.cx - 0.5], [0, cam0.f, cam0.cy - 0.5], [0, 0, 1.0]]
    )  # (the rig's lens in OpenCV's convention: its center is half a pixel before the model's)
    intr = Intrinsics(K, np.zeros(5), (cam0.w, cam0.h), 0.2, 40, True)
    path = tmp_path / "calibration.json"
    with_board(path, {"rms_px": 0.5}, intr.to_json())
    px_map = Applied.load(path).pixel_map(cam0)
    R, x = synth.level_plate(cam0)
    ball = x + np.array([100.0, 0.0, cam0.plate_top + 20.0])
    m, _ = synth.truth(cam0, R, ball, 20.0)
    img = synth.render(cam0, R, x, ball, 20.0, synth.Imaging(markers=False, glare=False), np.random.default_rng(0))
    det = Detector(DetectorSpec(), cam0.f, (cam0.cx, cam0.cy)).detect(img)
    assert det is not None
    corner = to_model(intr, m - 0.5, cam0).reshape(-1)  # (the corner OpenCV reports for this point)
    assert np.hypot(*(px_map(det.px).reshape(-1) - corner)) < 0.15
    assert np.hypot(*(corner - m)) < 0.01
    bent = Intrinsics(K, np.array([-0.2, 0.05, 0.001, -0.001, 0.01]), (cam0.w, cam0.h), 0.2, 40, True)
    with_board(path, {"rms_px": 0.5}, bent.to_json())
    raw = Lens.of(bent).to_raw(m.reshape(1, 2), cam0)  # (the bent lens's OpenCV pixel for this point)
    assert np.allclose(Applied.load(path).pixel_map(cam0)(raw + 0.5), to_model(bent, raw, cam0), atol=0.01)
    assert np.allclose(to_model(bent, raw, cam0).reshape(-1), m, atol=0.01)


def test_stale_or_twin_model_falls_back_to_the_rigs_camera(tmp_path, rig_json):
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
    path = tmp_path / "calibration.json"
    for change in ({"stale": "selfcal@rev 3"}, {"twin_suspect": True}):
        with_board(path, {**base, **change}, intr.to_json())
        ap = Applied.load(path)
        assert ap.model is None and ap.camera(cam0) is cam0


def test_module_imports_without_mujoco():
    code = (
        "import sys; sys.path.insert(0, %r)\nimport host.rules.applied\nprint(sorted(m for m in ('mujoco', 'coal') if m in sys.modules))"
        % str(ROOT)
    )
    r = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stderr[-800:]
    assert r.stdout.strip() == "[]", r.stdout


def test_a_flat_calibration_applies_nothing(tmp_path):
    """A flat file (legmap, sign, zero: host/cal/calib.py's) applies nothing (an all-zero `zero` is none): the real hub starts on it."""
    p = tmp_path / "calibration.json"
    p.write_text(
        json.dumps({"version": 1, "legmap": [1, 2, 3, 4, 5, 6], "sign": [1] * 6, "turns": [0] * 6, "zero": [0.0] * 6})
    )
    assert Applied.load(p) == Applied()


def test_a_flat_calibration_applies_the_zero_the_real_hub_trims_by(tmp_path):
    """REAL's zero is the vision zero's record in the hubs' flat store : Applied.zero is that."""
    p = tmp_path / "calibration.json"
    z = [0.01, -0.02, 0.0, 0.003, 0.0, -0.1]
    p.write_text(json.dumps({"version": 1, "legmap": [1, 2, 3, 4, 5, 6], "sign": [1] * 6, "turns": [0] * 6, "zero": z}))
    ap = Applied.load(p)
    assert ap.zero is not None and np.allclose(ap.zero, z)
    p.write_text(
        json.dumps({"version": 1, "zero": [0.0, "x"]})
    )  # not a zero (a short or non-numeric list): nothing applied
    assert Applied.load(p).zero is None


def test_a_flat_calibration_applies_its_boards_camera_and_lens(tmp_path, rig_json):
    """Balance still sees with the board-fitted camera (REAL's is 240° off the CAD's about its axis)."""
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
    """The board stream's lag and the ball head's are two measurements, neither stands in for the other (#1056)."""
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
    from ident.sim import World

    assert Opening().ball == World().ball == BENCH
    assert Applied().latency == World().camera.latency == TAU_NOMINAL
    assert Applied(tau=0.0).latency == 0.0
