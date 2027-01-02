"""host/emu/espwire.py: the emulated ESP's lines are the firmware's (checksummed, its answers' words), and its IMU reads the plate it rides on."""

import json
from types import SimpleNamespace

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from core import paths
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


IDEAL_GYRO = {
    "bias_rad_s": np.zeros(3),
    "gyro_gain": np.ones(3),
}  # (an ideal gyro: the models' own body rate, to the count)


def moving(pose_of, lever=LEVER, **gyro):
    """A wire on a plate whose pose at plant time t is pose_of(t) (mm, deg). `gyro`: the wire's gyro (default: REAL's fit)."""
    p = SimpleNamespace(t=0.0, plant=None)
    p.plant = SimpleNamespace(pose=lambda: np.asarray(pose_of(p.t), float))
    b = SimpleNamespace(app=App(), world=SimpleNamespace(p=p))
    return b, E.EspWire(b, axes=AXES, lever=lever, **gyro)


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
    assert all(
        np.allclose(g, want, atol=1e-4) for g in got
    )  # (the lever arm does not move at rest: no acceleration term)


def test_a_translation_acceleration_is_the_plates_specific_force_in_the_plate_frame(quiet):
    a = np.array([300.0, -200.0, 1500.0])  # mm/s² (~0.15 g)
    rpy = [10.0, -5.0, 20.0]
    b, w = moving(
        lambda t: np.r_[0.5 * a * t * t, rpy]
    )  # x(t) = a t² / 2: a constant acceleration a, the plate turned by rpy
    want = AXES.T @ (rot([0, 0, 0, *rpy]).T @ (a * 1e-3 / IM.G0 + EZ))  # f = Rᵀ(a/g0 + e_z)
    got = [reading(b, w, t) for t in (0.50, 0.51, 0.52, 0.53, 0.54)]
    assert all(np.allclose(g, want, atol=1e-4) for g in got[2:])  # (the first two have no history: p̈ = 0 there)


def test_a_turn_about_the_centre_gives_the_centripetal_term_at_the_lever_arm(quiet):
    om = 3.0  # rad/s about z through the origin: the IMU's place moves on a circle of radius |r_xy|
    b, w = moving(lambda t: [0, 0, 0, 0, 0, np.degrees(om * t)])
    want = AXES.T @ (
        np.cross([0, 0, om], np.cross([0, 0, om], LEVER * 1e-3)) / IM.G0 + EZ
    )  # ω×(ω×r)/g0 + Rᵀe_z (= e_z for a yaw)
    got = [reading(b, w, t) for t in (1.0, 1.01, 1.02, 1.03, 1.04, 1.05)]
    assert all(
        np.allclose(g, want, atol=1e-4) for g in got[4:]
    )  # (three centres from the fifth sample: the quadratic extrapolation)
    assert np.linalg.norm(want - AXES.T @ EZ) > 0.1  # (the term is not small here: ~0.13 g)


def test_the_runtime_lever_arm_is_the_cad_mount_the_build_stored():
    """The emulator's lever arm (the rig's `imu` section, written by the build) is the CAD's measurement (cad/imu.step through twin/imu.py)."""
    assert np.allclose(IM.lever(), IM.plate_frame().r, atol=1e-9)


def sweep(t):
    """A moving pose trajectory (mm, deg): a 3 Hz 8 mm translation, ±5° roll, a 2 Hz pitch, a yaw."""
    return [8 * np.sin(2 * np.pi * 3 * t), 5 * np.cos(2 * np.pi * 2 * t), 4 * np.sin(2 * np.pi * 1.3 * t),
            5 * np.sin(2 * np.pi * 3 * t), 3 * np.sin(2 * np.pi * 2.2 * t), 4 * np.sin(2 * np.pi * 1.7 * t + 1)]  # fmt: skip


def rates(b, w, T) -> np.ndarray:
    """The gyro's samples at the times T, rad/s, in the plate's frame (AXES orthonormal)."""
    out = []
    for t in T:
        b.world.p.t = t
        got = IM.parse(w.sample(t))
        assert got is not None, "the sample line did not parse"
        out.append(AXES @ got[1])
    return np.array(out)


@pytest.mark.parametrize(
    "fs, tol", [(100.0, 0.01), (200.0, 0.003)]
)  # (of the rate's own peak; measured 0.46 % and 0.11 %: the reference is a discrete model too)
def test_the_gyro_is_the_models_body_rate_at_the_sample_instant(quiet, fs, tol):
    """On the sweep, the wire's gyro is imudyn's body rate (`motion().w`, the ideal sensor: no lag) at the sample's own instant. The old
    gyro, a backward difference, lagged half a spacing: 8.2 % of the peak off at 100 Hz, 4.1 % at 200 Hz on this sweep (#431). The error that remains
    is the two discrete models' own (imudyn's linear interpolation of the midpoint rates, the wire's quadratic extrapolation)."""
    T = np.arange(0.0, 3.0, 1 / fs)
    b, w = moving(sweep, **IDEAL_GYRO)
    got = rates(b, w, T)
    want = D.motion(T, np.array([sweep(t) for t in T])).w
    s = slice(10, -10)  # (the first samples' history, and the motion's edge)
    peak = np.linalg.norm(want, axis=1).max()
    err = np.abs(got[s] - want[s]).max()
    assert err < tol * peak, (err, peak, err / peak)


def test_the_gyro_and_the_accelerometer_share_one_instant(quiet):
    """A pure sinusoidal roll: the gyro's phase is the plate's own at t, as the accelerometer's (the rate at t is ω A cos ωt; a lag of a
    half spacing at 100 Hz would show as a phase error of ω Δ/2 = 0.09 rad here)."""
    fs, f = 100.0, 3.0
    T = np.arange(0.0, 2.0, 1 / fs)
    b, w = moving(lambda t: [0, 0, 0, 5 * np.sin(2 * np.pi * f * t), 0, 0], **IDEAL_GYRO)
    got = rates(b, w, T)[10:, 0]
    want = np.radians(5) * 2 * np.pi * f * np.cos(2 * np.pi * f * T[10:])
    assert np.abs(got - want).max() < 0.005 * want.max()


def test_at_rest_the_gyro_is_zero_apart_from_the_noise():
    pose = [0, 0, 0, 6.0, -4.0, 10.0]
    b, w = moving(lambda t: pose, **IDEAL_GYRO)
    got = rates(b, w, 0.5 + 0.01 * np.arange(3000))
    assert np.abs(got.mean(axis=0)).max() < 4 * E.NOISE_RAD / np.sqrt(len(got))  # (zero mean: no rate, no bias)
    assert np.allclose(got.std(axis=0), E.NOISE_RAD, rtol=0.1)  # (the white noise's σ, no more)


def test_at_rest_without_noise_the_gyro_reads_zero_to_the_count(quiet):
    b, w = moving(lambda t: [0, 0, 0, 6.0, -4.0, 10.0], **IDEAL_GYRO)
    assert np.abs(rates(b, w, 0.5 + 0.01 * np.arange(20))).max() < IM.RESET.rad_per_count


def test_the_first_samples_and_those_after_a_rate_change_degrade_order_without_blowing_up(quiet):
    """A constant 1 rad/s turn about x: every order has the exact rate; with no history the rate is 0 (not NaN, not a spike). A step in the
    rate (1 → 2 rad/s): the quadratic extrapolation overshoots by its weights (0.375, −1.25, 1.875: at most 2.875 here), bounded, and it settles in
    three samples. `imu N` (a new stream) forgets the history: the order drops again."""
    b, w = moving(
        lambda t: [0, 0, 0, np.degrees(1.0 * t) if t < 1.0 else np.degrees(1.0 + 2.0 * (t - 1.0)), 0, 0], **IDEAL_GYRO
    )
    T = 0.9 + 0.01 * np.arange(30)
    got = rates(b, w, T)[:, 0]
    assert got[0] == 0.0  # (no history)
    assert (
        abs(got[1] - 1.0) < 1e-3 and abs(got[2] - 1.0) < 1e-3
    )  # (one midpoint: the backward difference; two: linear: exact for a constant rate)
    assert np.isfinite(got).all() and got.max() < 3.0 and got[1:].min() > 0.0  # (the 1 → 2 step's overshoot is bounded)
    assert np.allclose(got[-5:], 2.0, atol=1e-3)  # (settled)
    assert w.answer("imu 100").startswith("ok imu rate=100") and w.track == []
    b.world.p.t = T[-1] + 0.02
    first = IM.parse(w.sample(T[-1] + 0.02))
    assert first is not None and first[1][0] == 0.0  # (the stream's first sample again has no history)


def test_the_sensor_is_the_model_the_calibration_fits(quiet):
    """On a moving pose trajectory (3 Hz 8 mm translation, ±5° roll, a 2 Hz pitch, a yaw), the wire's specific force is imudyn's model at
    level 0 and the lever arm (`Terms.at`), to 1 % of the translation's own peak. Both are discrete: imudyn's motion() differences the
    poses with a stencil two samples wide, whose error is (ωΔ)²/3 (measured: 1.2 % of the peak at 100 Hz, 0.3 % at 200 Hz); the wire's
    error is of the same order at 200 Hz (measured: 0.3 %), so the test runs at 200 Hz."""
    fs = 200.0
    T = np.arange(0.0, 3.0, 1 / fs)
    b, w = moving(sweep)
    got = np.array([AXES @ reading(b, w, t) for t in T])  # the plate's frame (AXES orthonormal)
    want = D.terms(D.motion(T, np.array([sweep(t) for t in T]))).at(np.zeros(2), LEVER)
    s = slice(10, -10)  # (the first samples' history, and the motion's edge)
    peak = 8e-3 * (2 * np.pi * 3) ** 2 / IM.G0  # g: the translation's own peak
    err = np.abs(got[s] - want[s]).max()
    assert err < 0.01 * peak, (err, peak)


def test_imu_avg_and_the_accelerometer_filter_answer_as_the_firmware_does(quiet):
    """firmware/esp32c3-link/src/imu.cpp: `imu avg <n>` (1-16, and rate x n at most 1000 reads a second), `imu cfg` with a fourth word (the
    accelerometer's filter 0-7) adds ` adlpf=` to its answer, an unset filter leaves the answer as before, `imu 0` puts the average back to the
    default 5 (so a stream is 200 lines/s at most unless `imu avg 1` says every read is a line)."""
    _, w = moving(lambda t: [0, 0, 0, 0, 0, 0])
    assert w.answer("imu cfg 1 1 3") == "ok imu accel=4g gyro=500dps dlpf=3"  # (the three-word form: unchanged)
    assert w.answer("imu cfg 1 1 3 4") == "ok imu accel=4g gyro=500dps dlpf=3 adlpf=4"
    assert w.answer("imu cfg 1 1 3 8").startswith("? imu cfg")
    assert w.answer("imu avg 5") == "ok imu avg=5"
    assert w.answer("imu 200") == "ok imu rate=200"  # (200 x 5 = 1000: the limit)
    assert w.answer("imu avg 6").startswith("? imu avg")  # (1200 reads a second)
    assert w.answer("imu avg 0").startswith("? imu avg") and w.answer("imu avg 17").startswith("? imu avg")
    assert w.answer("imu 500") == "ok imu rate=200"  # (clamped to the reads a second the sensor gives)
    assert (
        w.answer("imu 0") == "ok imu rate=0" and w.answer("imu 500") == "ok imu rate=200"
    )  # (the stop put the average back to the default 5)
    assert w.answer("imu avg 1") == "ok imu avg=1" and w.answer("imu 500") == "ok imu rate=500"


def test_reading_imu_rate_preserves_the_running_stream(quiet):
    _, wire = moving(lambda t: [0, 0, 0, 0, 0, 0])
    assert wire.answer("imu rate 010203ab") == "ok imu rate=0 query=010203ab"
    assert wire.answer("imu 200") == "ok imu rate=200"
    wire.sample(0.01)
    wire.sample(0.015)
    before = (wire.next_sample, tuple(wire.track), wire.avg)
    assert wire.answer("imu rate 010203ac") == "ok imu rate=200 query=010203ac"
    assert wire.answer("imu rate 010203AZ").startswith("? imu rate")
    assert (wire.next_sample, tuple(wire.track), wire.avg) == before
    assert wire.answer("imu 0") == "ok imu rate=0"
    assert wire.answer("imu rate 010203ad") == "ok imu rate=0 query=010203ad"


def test_the_default_gyro_is_the_fit_read_the_way_the_alarm_inverts_it(quiet):
    """The default wire's gyro is REAL's fit (result.json `fit`, read here and not copied): at rest it reads the bias, and a roll reads through the
    gains. The alarm's own inverse (rtcore machines/stewart/core/gyro.rs: MOUNT = the sensor's axes over the gains, by column, taking the bias out) gives the plate's
    rate back, to the count."""
    fit = json.loads((paths.ROOT / "design" / "imu" / "2026-12-21-gyro-residual" / "result.json").read_text())["fit"]
    k, bias = np.asarray(fit["k"], float), np.radians(fit["bias_dps"])
    axes = IM.sensor_axes()
    mount = axes / k
    p = SimpleNamespace(t=0.0, plant=None)
    p.plant = SimpleNamespace(pose=lambda: np.array([0, 0, 0, 4 * np.sin(2 * np.pi * 0.5 * p.t), 0, 0]))
    b = SimpleNamespace(app=App(), world=SimpleNamespace(p=p))
    w = E.EspWire(b, axes=axes)
    w.answer("imu cfg 1 1 3")
    rate = np.radians(4) * 2 * np.pi * 0.5
    got = []
    for t in 1.0 + np.arange(400) / 200.0:
        p.t = t
        sample = IM.parse(w.sample(t), IM.RANGE)
        assert sample is not None
        plate = mount @ (sample[1] - bias)
        if t > 1.1:
            got.append((plate[0] - rate * np.cos(2 * np.pi * 0.5 * t), plate[1], plate[2]))
    err = np.abs(np.asarray(got)).max(axis=0)
    assert np.all(err < 3 * IM.RANGE.rad_per_count), (
        err
    )  # (the roll's rate on x, and nothing on y or z, to the count's rounding)
    assert np.allclose(bias, w.bias_w) and np.allclose(k, w.gain_w)
