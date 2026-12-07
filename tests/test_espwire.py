"""host/emu/espwire.py: the emulated ESP's lines are the firmware's (checksummed, its answers' words), and its IMU reads the plate it rides on."""

from types import SimpleNamespace

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from host.cal import imudyn as D
from host.emu import espwire as E
from host.sense import imumount as IM


class App:
    def __init__(self):
        self.esp, self.down, self.up = False, bytearray(), []

    def set_esp(self, on):
        self.esp = on

    def aux_out(self):
        out, self.down[:] = bytes(self.down), b""
        return out

    def aux_rx(self, t, data):
        self.up.append(data)


def board(pose):
    p = SimpleNamespace(t=0.0, plant=SimpleNamespace(pose=lambda: np.asarray(pose, float)))
    return SimpleNamespace(app=App(), world=SimpleNamespace(p=p))


def said(b) -> list[str]:
    buf = bytearray(b"".join(b.app.up))
    b.app.up.clear()
    return E.lines(buf)


def test_a_line_is_checksummed_and_a_bad_one_dropped():
    buf = bytearray(E.nmea("imu 100") + b"$imu 5*00\r\n" + E.nmea("ping"))
    assert E.lines(buf) == ["imu 100", "ping"] and not buf


def test_the_wire_attaches_the_link_beats_and_answers():
    b = board(np.zeros(6))
    w = E.EspWire(b, axes=np.eye(3))
    b.app.down += E.nmea("G474,1") + E.nmea("imu cfg 1 1 3") + E.nmea("bogus")
    w.pump()
    assert b.app.esp and said(b) == ["ok imu accel=4g gyro=500dps dlpf=3", "? bogus", "ESP,0,0"]
    assert w.next_event() == 1 / E.HEARTBEAT_HZ  # (no stream: the next beat)


def test_a_sample_is_the_plates_gravity_in_the_sensors_axes():
    pose = [0, 0, 0, 6.0, -4.0, 10.0]
    b = board(pose)
    axes = IM.sensor_axes()
    w = E.EspWire(b, axes=axes)
    b.app.down += E.nmea("imu cfg 1 1 3") + E.nmea("imu 100")
    w.pump()
    got = [IM.parse(s, IM.Range(1, 1, 3)) for s in said(b)]
    f = next(x[0] for x in got if x is not None)
    R = Rotation.from_euler("ZYX", np.asarray(pose)[[5, 4, 3]], degrees=True)
    assert np.allclose(f, axes.T @ R.inv().apply([0, 0, 1]), atol=5 * E.NOISE_G)
    assert w.next_event() == 0.01  # (the next sample, 1/100 s on)


# The specific force at the IMU's place (espwire sample): the plate's linear acceleration and the lever arm, against the model the dynamic
# calibration fits (host/cal/imudyn.py motion, terms). Synthetic lever arm and sensor axes: nothing here reads the built rig.
LEVER = np.array([120.0, -60.0, 30.0])  # mm
AXES = Rotation.from_euler("xyz", [10.0, 20.0, 30.0], degrees=True).as_matrix()
EZ = np.array([0.0, 0.0, 1.0])


@pytest.fixture
def quiet(monkeypatch):
    """No white noise: the model's own terms, to the counts (the count's rounding stays)."""
    monkeypatch.setattr(E, "NOISE_G", 0.0)
    monkeypatch.setattr(E, "NOISE_RAD", 0.0)


def moving(pose_of, lever=LEVER):
    """A wire on a plate whose pose at plant time t is pose_of(t) (mm, deg)."""
    p = SimpleNamespace(t=0.0, plant=None)
    p.plant = SimpleNamespace(pose=lambda: np.asarray(pose_of(p.t), float))
    b = SimpleNamespace(app=App(), world=SimpleNamespace(p=p))
    return b, E.EspWire(b, axes=AXES, lever=lever)


def reading(b, w, t) -> np.ndarray:
    """The sample at t, in g, sensor axes (as the host parses it, at the reset range)."""
    b.world.p.t = t
    got = IM.parse(w.sample(t))
    assert got is not None, "the sample line did not parse"
    return got[0]


def rot(pose) -> np.ndarray:
    return Rotation.from_euler("ZYX", np.asarray(pose, float)[[5, 4, 3]], degrees=True).as_matrix()


def test_at_rest_the_reading_is_gravity_in_the_sensors_axes(quiet):
    pose = [0, 0, 0, 6.0, -4.0, 10.0]
    b, w = moving(lambda t: pose)
    got = [reading(b, w, t) for t in (0.5, 0.51, 0.52)]
    want = AXES.T @ (rot(pose).T @ EZ)
    assert all(np.allclose(g, want, atol=1e-4) for g in got)  # (the lever arm does not move at rest: no acceleration term)


def test_a_translation_acceleration_is_the_plates_specific_force_in_the_plate_frame(quiet):
    a = np.array([300.0, -200.0, 1500.0])  # mm/s² (~0.15 g)
    rpy = [10.0, -5.0, 20.0]
    b, w = moving(lambda t: np.r_[0.5 * a * t * t, rpy])  # x(t) = a t² / 2: a constant acceleration a, the plate turned by rpy
    want = AXES.T @ (rot([0, 0, 0, *rpy]).T @ (a * 1e-3 / IM.G0 + EZ))  # f = Rᵀ(a/g0 + e_z)
    got = [reading(b, w, t) for t in (0.50, 0.51, 0.52, 0.53, 0.54)]
    assert all(np.allclose(g, want, atol=1e-4) for g in got[2:])  # (the first two have no history: p̈ = 0 there)


def test_a_turn_about_the_centre_gives_the_centripetal_term_at_the_lever_arm(quiet):
    om = 3.0  # rad/s about z through the origin: the IMU's place moves on a circle of radius |r_xy|
    b, w = moving(lambda t: [0, 0, 0, 0, 0, np.degrees(om * t)])
    want = AXES.T @ (np.cross([0, 0, om], np.cross([0, 0, om], LEVER * 1e-3)) / IM.G0 + EZ)  # ω×(ω×r)/g0 + Rᵀe_z (= e_z for a yaw)
    got = [reading(b, w, t) for t in (1.0, 1.01, 1.02, 1.03, 1.04, 1.05)]
    assert all(np.allclose(g, want, atol=1e-4) for g in got[4:])  # (three centres from the fifth sample: the quadratic extrapolation)
    assert np.linalg.norm(want - AXES.T @ EZ) > 0.1  # (the term is not small here: ~0.13 g)


def test_the_runtime_lever_arm_is_the_cad_mount_the_build_stored():
    """The emulator's lever arm (the rig's `imu` section, written by the build) is the CAD's measurement (cad/imu.step through twin/imu.py)."""
    assert np.allclose(IM.lever(), IM.plate_frame().r, atol=1e-9)


def test_the_sensor_is_the_model_the_calibration_fits(quiet):
    """On a moving pose trajectory (3 Hz 8 mm translation, ±5° roll, a 2 Hz pitch, a yaw), the wire's specific force is imudyn's model at
    level 0 and the lever arm (`Terms.at`), to 1 % of the translation's own peak. Both are discrete: imudyn's motion() differences the
    poses with a stencil two samples wide, whose error is (ωΔ)²/3 (measured: 1.2 % of the peak at 100 Hz, 0.3 % at 200 Hz); the wire's
    error is of the same order at 200 Hz (measured: 0.3 %), so the test runs at 200 Hz."""
    fs = 200.0
    T = np.arange(0.0, 3.0, 1 / fs)

    def pose_of(t):
        return [8 * np.sin(2 * np.pi * 3 * t), 5 * np.cos(2 * np.pi * 2 * t), 4 * np.sin(2 * np.pi * 1.3 * t),
                5 * np.sin(2 * np.pi * 3 * t), 3 * np.sin(2 * np.pi * 2.2 * t), 4 * np.sin(2 * np.pi * 1.7 * t + 1)]  # fmt: skip

    b, w = moving(pose_of)
    got = np.array([AXES @ reading(b, w, t) for t in T])  # the plate's frame (AXES orthonormal)
    want = D.terms(D.motion(T, np.array([pose_of(t) for t in T]))).at(np.zeros(2), LEVER)
    s = slice(10, -10)  # (the first samples' history, and the motion's edge)
    peak = 8e-3 * (2 * np.pi * 3) ** 2 / IM.G0  # g: the translation's own peak
    err = np.abs(got[s] - want[s]).max()
    assert err < 0.01 * peak, (err, peak)
