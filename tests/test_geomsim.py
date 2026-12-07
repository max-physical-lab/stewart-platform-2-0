"""The identified legs in the simulated machine (kin/mech.py `identified_rig`, plant/identified.py, host/emu/geomsim.py): the identified rig
is ik_of's in the rest frame; the plant's closed chain (MJCF welds, solved by MuJoCo's own joints) gives ik_of's pose; the emulator's
calibration puts the host's encoder frame on the identified IK; the file is the store's accepted identification and is refused for another CAD."""

import json

import mujoco
import numpy as np
import pytest
from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation

from host.emu import geomsim as GSIM
from kin import lash as LA
from kin import mech as MK
from kin.crank import ZERO, CrankIK, pose_of
from tests.built import fresh_rig


def _d(seed: int = 3, scale: float = 0.6) -> np.ndarray:
    """Deviations of machining size (the identification's own prior, scaled)."""
    return (np.random.default_rng(seed).normal(0, 1, (6, MK.NL)) * MK.SD * scale).ravel()


def _poses(n: int, seed: int = 7) -> np.ndarray:
    return ZERO + np.random.default_rng(seed).uniform(-1, 1, (n, 6)) * np.array([12, 12, 8, 3, 3, 6])


def test_identified_rig_is_ik_of_in_the_rest_frame():
    rig, d = fresh_rig(), _d()
    ik, q0 = MK.ik_of(CrankIK(rig), d), MK.pose0(rig, d)
    cr = CrankIK(MK.identified_rig(rig, d))
    assert np.allclose(cr.reach(ZERO)[0], 0.0, atol=1e-12)  # the rest: the crank at 0 at pose 0
    for p in _poses(30):
        qa, oa = ik.reach(p)
        qb, ob = cr.reach(p)
        assert oa.all() and ob.all()
        assert np.abs(qb + q0 - qa).max() < 1e-12  # encoder = rest + q0


def _plate_pose(plant, theta: np.ndarray) -> np.ndarray:
    """The plate's pose [mm, deg] when the plant's cranks stand at the rest angles `theta`: the six welds closed by MuJoCo's own joints
    (every passive hinge and the plate's free joint solved; the cranks are the drives' and stay put)."""
    m, d = plant.m, plant.d
    plate_adr = m.jnt_qposadr[m.joint("plate").id]
    plate = set(range(plate_adr, plate_adr + 7))
    crank = set(int(a) for a in plant.a_adr)
    free = np.array([a for a in range(m.nq) if a not in plate and a not in crank])
    d.qpos[plant.a_adr] = theta

    def residual(x: np.ndarray) -> np.ndarray:
        d.qpos[free] = x[: len(free)]
        d.qpos[plate_adr : plate_adr + 3] = x[len(free) : len(free) + 3]
        d.qpos[plate_adr + 3 : plate_adr + 7] = Rotation.from_rotvec(x[len(free) + 3 :]).as_quat(scalar_first=True)
        mujoco.mj_kinematics(m, d)
        out = []
        for i in range(6):
            tip, up = d.site(f"tip{i}"), d.site(f"up{i}")
            out += [tip.xpos - up.xpos, (Rotation.from_matrix(up.xmat.reshape(3, 3)).inv() * Rotation.from_matrix(tip.xmat.reshape(3, 3))).as_rotvec()]
        return np.concatenate(out)

    x0 = np.concatenate([d.qpos[free], d.qpos[plate_adr : plate_adr + 3], np.zeros(3)])
    r = least_squares(residual, x0, xtol=1e-15, ftol=1e-15, gtol=1e-15, max_nfev=400)
    assert np.abs(residual(r.x)).max() < 1e-10, "the welds do not close at these cranks"
    centre = np.asarray(plant.rig["platform"]["center"], float)
    R = Rotation.from_quat(d.qpos[plate_adr + 3 : plate_adr + 7], scalar_first=True).as_matrix()
    return pose_of(R, d.qpos[plate_adr : plate_adr + 3] * 1e3 - centre)


def test_identified_plant_closed_chain_gives_ik_of_pose():
    from plant.plant import Plant

    rig, d = fresh_rig(), _d()
    plant = Plant(None, mech=d)  # (ball None: the links and welds only)
    ik, q0 = MK.ik_of(CrankIK(rig), d), MK.pose0(rig, d)
    assert np.allclose(plant.encoder0, q0, atol=1e-12)
    assert plant.rig["legs"][0]["lower"] != rig["legs"][0]["lower"]  # the plant is the identified machine, not CAD's
    for p in _poses(3, seed=11):
        q_enc, ok = ik.reach(p)
        assert ok.all()
        got = _plate_pose(plant, q_enc - q0)  # the crank is at its rest angle: encoder less q0
        assert np.abs(got - ik.forward(q_enc)).max() < 1e-6, (got, p)  # mm and deg


def test_backlash_readings_are_the_host_frame_encoders_at_the_plate_pose():
    """The drives' backlash (kin/lash.py): a crank sits beta/2 off its encoder toward the side its load holds it on, so the encoders read the
    cranks less that offset at the pose. The plant's readings, with its encoder0, are then the host's LashIK angles (its reach) at the pose the
    plate is in, and its stepper's shaft reference follows the same offset (the drive's servo tracks the encoder, not the crank)."""
    from plant.plant import Plant
    from plant.stepper import Q0

    rig, d = fresh_rig(), _d()
    beta = np.random.default_rng(5).uniform(0.5, 2.0, 6) * np.radians(1.0)  # the drives' backlash: 0.5 to 2 deg each
    plant = Plant(None, mech=d, lash=beta)
    assert np.allclose(plant.q0, 0.0, atol=1e-9)  # the rest: the crank's qpos at pose 0 is its rest angle
    ik_geo = MK.ik_of(CrankIK(rig), d)
    host = plant.host_ik  # the LashIK in the host's frame
    for p in _poses(3, seed=13):
        q_geo, ok = ik_geo.reach(p)
        assert ok.all()
        _plate_pose(plant, q_geo - plant.encoder0)  # the plate in the pose p: the cranks at their rest angles
        plant.sync_backlash()
        readings = plant.d.qpos[plant.a_adr] - plant.q0 - plant.off  # what the encoders read: the crank less the offset
        assert np.abs(plant.off).max() > np.radians(0.05)  # (the offset is there: the check is not vacuous)
        assert np.allclose(readings + plant.encoder0, host.reach(p)[0], atol=1e-9)
        assert plant._stepper is not None
        assert np.allclose(plant._stepper.G[Q0 : Q0 + 6], plant.q0 + plant.off)  # the drive's shaft reference is the encoder's


def test_emulator_host_frame_is_the_identified_encoder_frame():
    from host.emu import board as B

    rig, d = fresh_rig(), _d()
    cad = B.build(seed=1, plant="mujoco")
    ident = B.build(seed=1, plant="mujoco", mech=d)
    # the host reads firmware q + zero: at pose 0 that is the identified encoder angles (what the host's IK expects)
    assert np.allclose(np.array(ident.calib.zero) + ident.err, MK.pose0(rig, d), atol=1e-12)
    # CAD's zero is what it was: the encoders' error taken back out
    assert np.allclose(np.array(cad.calib.zero), -cad.err, atol=1e-12)


def test_identified_file_is_the_store_s_accepted_fit_and_refused_for_another_cad(tmp_path):
    rig, d = fresh_rig(), _d()
    store = tmp_path / "calibration.json"
    beta = np.radians([1.0, 1.5, 0.8, 2.0, 1.2, 0.9])
    store.write_text(
        json.dumps(
            {
                "mech": {"legs": d.tolist(), "names": list(MK.NAMES), "lash": beta.tolist(), "lash_band": LA.BAND},
                "geomfit": {"accepted": True, "at": "2026-12-01T00:00:00"},
            }
        )
    )
    out = tmp_path / "identified.json"
    assert GSIM.load(rig, out) is None  # no file: CAD
    GSIM.export(store, out, rig)
    got = GSIM.load(rig, out)
    assert got is not None
    assert np.array_equal(got["legs"], d)
    assert np.array_equal(got["lash"], beta)  # the backlash travels with the legs
    assert GSIM.sections(got)["mech"]["lash"] == beta.tolist()
    other = json.loads(json.dumps(rig))
    other["legs"][0]["crank_len"] += 0.5  # a CAD change: the identification is for another machine
    with pytest.raises(ValueError, match="another rig.json"):
        GSIM.load(other, out)
    store.write_text(json.dumps({"mech": {"legs": d.tolist(), "names": list(MK.NAMES)}, "geomfit": {"accepted": False}}))
    with pytest.raises(ValueError, match="no accepted"):
        GSIM.export(store, tmp_path / "rejected.json", rig)
    assert not (tmp_path / "rejected.json").exists()


def test_backlash_on_cads_legs_is_the_lash_ik_of_cads_reach():
    from plant.plant import Plant

    beta = np.radians(np.ones(6))
    plant = Plant(None, lash=beta)
    assert np.array_equal(plant.encoder0, np.zeros(6))
    assert isinstance(plant.host_ik, LA.LashIK) and np.array_equal(plant.host_ik.beta, beta)
    assert Plant(None).host_ik.__class__ is CrankIK


def test_crude_plant_with_identified_legs_is_refused():
    from host.emu import board as B

    with pytest.raises(ValueError, match="crude plant"):
        B.build(seed=1, plant="crude", mech=_d())


def test_backlash_offset_is_held_at_a_pose_it_cannot_solve(monkeypatch):
    from plant.plant import Plant

    rig, d = fresh_rig(), _d()
    plant = Plant(None, mech=d, lash=np.radians(np.full(6, 1.0)))
    q_geo, ok = MK.ik_of(CrankIK(rig), d).reach(_poses(1, seed=17)[0])
    assert ok.all()
    _plate_pose(plant, q_geo - plant.encoder0)
    plant.sync_backlash()
    held = plant.off.copy()
    assert np.abs(held).max() > np.radians(0.05)  # (a solved offset, not zero: the hold is what is tested)

    def refuse(pose):
        raise ValueError("no offset at this pose")

    monkeypatch.setattr(plant._lash, "offset", refuse)
    plant.sync_backlash()
    assert np.array_equal(plant.off, held)  # the last offset stands; the stepper keeps the reference it had


def test_refusals_say_what_to_do(tmp_path):
    rig, d = fresh_rig(), _d()
    store, out = tmp_path / "calibration.json", tmp_path / "identified.json"
    store.write_text(
        json.dumps(
            {
                "mech": {"legs": d.tolist(), "names": list(MK.NAMES), "lash": np.radians(np.ones(6)).tolist(), "lash_band": LA.BAND},
                "geomfit": {"accepted": True, "at": "2026-12-01T00:00:00"},
            }
        )
    )
    GSIM.export(store, out, rig)
    other = json.loads(json.dumps(rig))
    other["legs"][0]["crank_len"] += 0.5
    with pytest.raises(ValueError, match="will not start.*another rig.json"):  # the emulator and the SIM hub both start from load_or_refuse
        GSIM.load_or_refuse(other, out)
    rec = json.loads(out.read_text())
    rec["lash"][2] = -1e-4  # a file the export side would never write (it checks accepted only)
    out.write_text(json.dumps(rec))
    with pytest.raises(ValueError, match="negative backlash"):
        GSIM.load(rig, out)
