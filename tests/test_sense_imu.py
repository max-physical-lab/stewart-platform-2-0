"""host/sense/imu.py PlateIMU in the identification core (host/cal/geomsolve.py), plan S7: stills of three plate accelerometers and the
encoders (no camera) give back the base's level, each IMU's mount and bias. The stills are placed by the encoders through the legs (held);
the IMUs see roll and pitch only."""

from __future__ import annotations

import numpy as np
import pytest

from host.cal import geomsolve as ID
from host.sense.imu import ImuObs, PlateIMU
from kin.crank import CrankIK

LO, HI = np.array([-30.0, -30.0, 20.0, -12.0, -12.0, -25.0]), np.array([30.0, 30.0, 70.0, 12.0, 12.0, 25.0])


def _truth(imu: PlateIMU, rng) -> dict:
    return {"level": np.radians([0.8, -0.5]), "mount": rng.normal(0, np.radians(2.0), 3 * imu.n), "bias": rng.normal(0, 0.02, 3 * imu.n)}


def test_an_imu_is_no_pose_of_its_own():
    imu = PlateIMU(3)
    with pytest.raises(ValueError):
        imu.estimate(ImuObs(np.zeros((3, 3))), imu.zeros())


def test_a_level_plate_on_a_level_base_reads_one_g_up():
    imu = PlateIMU(2)
    assert np.allclose(imu.predict(np.zeros(6), imu.zeros()), [[0, 0, 1], [0, 0, 1]])


def test_the_encoders_and_three_imus_give_back_level_mounts_and_biases(rig_json):
    imu, ik0, rng = PlateIMU(3), CrankIK(rig_json), np.random.default_rng(7)
    truth = _truth(imu, rng)
    stills = []
    while len(stills) < 30:
        p = LO + (HI - LO) * rng.random(6)
        q, ok = ik0.reach(p)
        if not ok.all():
            continue
        f = imu.predict(p, truth) + rng.normal(0, 1e-3, (imu.n, 3))
        stills.append(ID.Still({"imu": ImuObs(f)}, q + rng.normal(0, np.radians(0.01), 6)))
    prob = ID.Problem({"imu": imu}, {"imu": imu.zeros(), ID.MECH: {"legs": np.zeros(66)}},
                      [("imu", "level"), ("imu", "mount"), ("imu", "bias")], ik0)
    fit = ID.solve(prob, stills, max_nfev=100)
    assert fit.status > 0, fit.status
    got = fit.values["imu"]
    assert np.degrees(np.abs(got["level"] - truth["level"])).max() < 0.05, np.degrees(got["level"] - truth["level"])
    # a mount and its bias trade against each other: ±12° of tilt swings the horizontal gravity by ~0.2 g, so 1 mg of noise per still
    # leaves ~0.1° (1.7 mg) between them over 30 stills; the level, which Balance needs, is common to all three IMUs and comes back to 0.02°
    assert np.degrees(np.abs(got["mount"] - truth["mount"])).max() < 0.25
    assert np.abs(got["bias"] - truth["bias"]).max() < 4e-3


def test_a_board_still_too_thin_to_place_is_not_placeable_not_a_fault(rig_json):
    """host/sense/board.py estimate: below 4 corners with no guess (PnP's minimum), below 3 with one: NotPlaceable, which the core's
    start_pose passes to the next source; with a guess, 3 corners still place it."""
    from host.sense import NotPlaceable
    from host.sense.board import BoardObs, VisionBoard
    from host.sense.lens import Lens
    from plant.camera import Camera
    from vision.target import Target

    cam = Camera(rig_json)
    vb = VisionBoard(rig_json, Target(), Lens(np.array([[cam.f, 0, cam.cx], [0, cam.f, cam.cy], [0, 0, 1.0]]), np.zeros(5)))
    p, pose = vb.zeros(), np.array([0.0, 0.0, 40.0, 0.0, 0.0, 0.0])
    ids = np.arange(0, vb.n, max(1, vb.n // 3))[:3]
    obs = BoardObs(ids, vb.predict(pose, p, ids))
    with pytest.raises(NotPlaceable):
        vb.estimate(obs, p)
    assert np.allclose(vb.estimate(obs, p, pose + [0.3, -0.2, 0.1, 0.05, 0, 0])[0], pose, atol=1e-3)
    with pytest.raises(NotPlaceable):
        vb.estimate(BoardObs(ids[:2], obs.raw[:2]), p, pose)
