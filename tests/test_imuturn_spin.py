"""host/calrun/imuturn.py `spin`: the gyro's hop between two rest windows, from the ESP's own sample lines (stamps, rates), synthetic."""

import numpy as np
from scipy.spatial.transform import Rotation

from host.cal import imucal
from host.calrun import imuturn as T
from host.sense import imumount as IM

CFG = IM.Range(1, 1, 3)


def line(t: float, w) -> str:
    c = np.round(np.asarray(w, float) / CFG.rad_per_count).astype(int)
    return f"imu 0 0 {int(round(1 / CFG.g_per_count))} {c[0]} {c[1]} {c[2]} 0 {int(round((t % 100) * 1e5)):07d}"


def rest_of(t0, t1, bias):
    return T.Rest(np.array([0.0, 0.0, 1.0]), np.asarray(bias, float), t0 % 100, t1 % 100)


def lines(t0, secs, w_of, hz=100.0):
    return [line(t0 + k / hz, w_of(k / hz)) for k in range(int(secs * hz))]


def test_a_constant_rate_about_the_plates_z_integrates_to_that_rotation():
    cal = imucal.ideal()  # (A = the rig's sensor axes; gain 1)
    axis = np.linalg.inv(cal.A) @ np.array([0.0, 0.0, 1.0])  # the sensor axis that is the plate's z
    w = 0.2 * axis  # rad/s
    out = T.spin(lines(10.0, 1.0, lambda s: w), rest_of(9.0, 9.99, [0, 0, 0]), rest_of(11.01, 12.0, [0, 0, 0]), cal)
    assert out is not None
    assert abs(np.degrees(Rotation.from_matrix(out).as_rotvec()[2]) - np.degrees(0.2 * 0.99)) < 0.3  # (99 steps of 10 ms)


def test_the_rest_windows_bias_is_removed_and_a_bias_that_drifts_across_the_hop_is_interpolated():
    cal = imucal.ideal()
    b0, b1 = np.array([0.05, -0.02, 0.01]), np.array([0.07, -0.02, 0.03])
    out = T.spin(lines(10.0, 1.0, lambda s: b0 + (b1 - b0) * s), rest_of(9.0, 9.99, b0), rest_of(11.01, 12.0, b1), cal)
    assert out is not None and np.degrees(np.linalg.norm(Rotation.from_matrix(out).as_rotvec())) < 0.1


def test_the_stamp_wrap_is_followed():
    cal = imucal.ideal()
    out = T.spin(lines(99.5, 1.0, lambda s: [0, 0, 0]), rest_of(98.5, 99.49, [0, 0, 0]), rest_of(0.52, 1.5, [0, 0, 0]), cal)
    assert out is not None


def test_a_hole_in_the_hop_or_too_few_samples_is_no_hop():
    cal = imucal.ideal()
    a, b = rest_of(9.0, 9.99, [0, 0, 0]), rest_of(11.5, 12.0, [0, 0, 0])
    holed = lines(10.0, 0.3, lambda s: [0, 0, 0]) + lines(10.6, 0.4, lambda s: [0, 0, 0])
    assert T.spin(holed, a, b, cal) is None
    assert T.spin(lines(10.0, 0.1, lambda s: [0, 0, 0]), a, b, cal) is None


def test_samples_outside_the_two_rest_windows_are_not_integrated():
    cal = imucal.ideal()
    inside = lines(10.0, 1.0, lambda s: [0, 0, 0])
    spurious = lines(8.0, 0.5, lambda s: [3, 3, 3]) + lines(13.0, 0.5, lambda s: [3, 3, 3])  # (before the first window, after the second)
    out = T.spin(spurious[:50] + inside + spurious[50:], rest_of(9.0, 9.99, [0, 0, 0]), rest_of(11.01, 12.0, [0, 0, 0]), cal)
    assert out is not None and np.degrees(np.linalg.norm(Rotation.from_matrix(out).as_rotvec())) < 0.05


def test_the_gyros_own_sensitivity_scales_the_hop():
    cal = imucal.ideal()
    k = imucal.Cal(cal.A, cal.ka, cal.ba, cal.level, None, np.array([1.1, 1.1, 1.1]))
    w = 0.2 * np.linalg.inv(cal.A) @ np.array([0.0, 0.0, 1.0])
    a, b = rest_of(9.0, 9.99, [0, 0, 0]), rest_of(11.01, 12.0, [0, 0, 0])
    r1, r2 = T.spin(lines(10.0, 1.0, lambda s: w), a, b, cal), T.spin(lines(10.0, 1.0, lambda s: w), a, b, k)
    assert r1 is not None and r2 is not None
    one, two = Rotation.from_matrix(r1).as_rotvec()[2], Rotation.from_matrix(r2).as_rotvec()[2]
    assert abs(two / one - 1 / 1.1) < 0.01
