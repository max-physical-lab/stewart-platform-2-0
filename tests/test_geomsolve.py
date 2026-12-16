"""host/cal/geomsolve.py with VisionBoard and the mechanism (kin/mech.py): stills of a hidden rig (camera off its place, lens off its
calibration, the legs' 66 deviations, the board's print bumped) give, after the fit, the crank angles the camera implies on poses
the fit never saw; and the vision-only fit (poses free, no encoders) finds a hidden lens correction and board map."""

import numpy as np

from host.cal import geomsolve as ID
from host.sense.board import BoardObs, VisionBoard
from host.sense.lens import Lens
from kin import mech as MK
from kin.crank import CrankIK
from hw.camera import Camera
from vision.target import Target

LO, HI = np.array([-30, -30, 10, -10, -10, -20]), np.array([30, 30, 70, 10, 10, 20])


def _world(rig_json, seed=3):
    cam = Camera(rig_json)
    vb = VisionBoard(
        rig_json, Target(), Lens(np.array([[cam.f, 0, cam.cx], [0, cam.f, cam.cy], [0, 0, 1.0]]), np.zeros(5))
    )
    rng = np.random.default_rng(seed)
    truth = {
        "board": {
            "lens": np.array([0.005, 0.004, 5, -3, 0.02, -0.01, 0.001, -0.001, 0.005]),
            "camera": rng.normal(0, [1, 1, 1, 0.3, 0.3, 0.3]),
            "map": rng.normal(0, 0.3, 3 * vb.n),
            "place": rng.normal(0, [1, 1, 0.5]),
        },
        ID.MECH: {
            "legs": rng.normal(
                0,
                np.tile([0.5, 0.5, 0.5, np.radians(0.5), np.radians(0.5), np.radians(1.5), 0.2, 0.5, 0.5, 0.5, 0.5], 6),
            )
        },
    }
    return vb, CrankIK(rig_json), truth, rng


def _stills(vb, ik0, truth, rng, n, seed, every=2):
    ikT = MK.ik_of(ik0, truth[ID.MECH]["legs"])
    out = []
    for p in LO + (HI - LO) * np.random.default_rng(seed).random((n, 6)):
        ids = np.arange(0, vb.n, every)
        raw = vb.predict(p, truth["board"], ids)
        ok = (raw[:, 0] > 20) & (raw[:, 0] < 1260) & (raw[:, 1] > 20) & (raw[:, 1] < 940)
        q = ikT.reach(p)[0]
        out.append(ID.Still({"board": BoardObs(ids[ok], raw[ok] + rng.normal(0, 0.05, (ok.sum(), 2)), 0.1)}, q))
    return out


def test_the_full_fit_gives_the_camera_implied_cranks_on_unseen_poses(rig_json):
    vb, ik0, truth, rng = _world(rig_json)
    truth["board"]["map"][:] = 0  # (the map is the vision-only test's)
    prob = ID.Problem(
        {"board": vb},
        {"board": vb.zeros(), ID.MECH: {"legs": np.zeros(66)}},
        [("board", "lens"), ("board", "camera"), ("board", "place"), (ID.MECH, "legs")],
        ik0,
    )
    before = np.array(
        [
            np.degrees(ID.camera_cranks(prob, prob.values, "board", s.obs["board"]) - s.q)
            for s in _stills(vb, ik0, truth, rng, 8, 9)
        ]
    )
    fit = ID.solve(prob, _stills(vb, ik0, truth, rng, 24, 1), max_nfev=40)
    e = np.array(
        [
            np.degrees(ID.camera_cranks(prob, fit.values, "board", s.obs["board"]) - s.q)
            for s in _stills(vb, ik0, truth, rng, 8, 9)
        ]
    )
    assert np.abs(before).max() > 1.0, np.abs(before).max()  # the hidden rig is far from the CAD one
    assert np.sqrt(np.mean(e**2)) < 0.04 and np.abs(e).max() < 0.12, (np.sqrt(np.mean(e**2)), np.abs(e).max())


def test_the_vision_only_fit_finds_the_lens_and_the_print(rig_json):
    vb, ik0, truth, rng = _world(rig_json, seed=4)
    held = {**truth["board"], "lens": np.zeros(9), "map": np.zeros(3 * vb.n)}
    prob = ID.Problem({"board": vb}, {"board": held}, [("board", "lens"), ("board", "map")])
    fit = ID.solve(prob, _stills(vb, ik0, truth, rng, 16, 1, every=1), max_nfev=30)
    assert fit.px_rms["board"] < 0.08, fit.px_rms  # the noise is 0.05 px a coordinate
    got = fit.values["board"]
    assert abs(got["lens"][2] - 5) < 1.0 and abs(got["lens"][4] - 0.02) < 0.005, got["lens"].round(4)
    dz = got["map"].reshape(-1, 3)[:, 2] - truth["board"]["map"].reshape(-1, 3)[:, 2]
    assert np.std(dz) < 0.1, np.std(dz)  # each corner's height, up to the frame the poses absorb
