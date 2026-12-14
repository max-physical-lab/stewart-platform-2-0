"""host/calrun/imuturn.py (#311): the plate IMU's gravity picks the whole turns of doubted legs, and refuses when no choice fits alone."""

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from host.base.refused import Refused
from host.calrun import imuturn, imuwindow
from host.cal import imucal
from host.link.calmodel import TURN
from host.sense import imumount as IM
from kin.crank import CrankIK
from tests.built import fresh_rig

POSE = np.array([3.0, -2.0, 0.0, 4.0, -3.0, 5.0])  # mm, deg (x y z roll pitch yaw): a plate at rest off home


@pytest.fixture(scope="module")
def setup():
    rig = fresh_rig()
    ik, axes = CrankIK(rig), IM.sensor_axes(rig)
    pose = POSE + np.array([0, 0, ik.forward(np.zeros(6), np.zeros(6))[2], 0, 0, 0])
    q = ik.solve(pose)
    R = Rotation.from_euler("ZYX", pose[[5, 4, 3]], degrees=True).as_matrix()
    f = axes.T @ (R.T @ imuturn.EZ)  # what the IMU reads at rest: the vertical in the sensor's frame
    return ik, axes, q, f


@pytest.mark.parametrize("leg,k", [(0, 1), (3, -1), (5, 1)])
def test_a_leg_a_turn_off_is_put_back(setup, leg, k):
    ik, axes, q, f = setup
    off = q.copy()
    off[leg] += k * TURN
    out, table = imuturn.choose(ik, off, [leg], axes, f)
    assert np.allclose(out, q) and table[0][0] < 0.01 and table[1][0] >= imuturn.APART_DEG


def test_two_doubted_legs(setup):
    ik, axes, q, f = setup
    off = q.copy()
    off[[1, 4]] += np.array([1, -1]) * TURN
    out, _ = imuturn.choose(ik, off, [1, 4], axes, f)
    assert np.allclose(out, q)


def test_a_gravity_no_choice_fits_is_refused(setup):
    ik, axes, q, _ = setup
    tilted = Rotation.from_euler("x", 20, degrees=True).as_matrix() @ axes.T @ imuturn.EZ
    with pytest.raises(Refused, match="no whole turns fit alone"):
        imuturn.choose(ik, q, [0], axes, tilted)


def test_mean_gravity_needs_samples():
    line = "imu 0 0 8192 0 0 0 0 1234567"  # ±4 g: 8192 counts a g
    g = imuturn.mean_gravity([line] * imuturn.MIN_SAMPLES + ["ok imu 100"])
    assert np.allclose(g, [0, 0, 1])
    with pytest.raises(Refused, match="IMU samples"):
        imuturn.mean_gravity([line] * (imuturn.MIN_SAMPLES - 1))


@pytest.mark.parametrize("per_read,reads,ok", [(30, 2, True), (10, 3, False)])
def test_gravity_reads_again_until_enough_samples(per_read, reads, ok):
    """REAL 12-07: one 1 s read in the probe (the drives on) gave 45 samples; reads are added up to WINDOWS until MIN_SAMPLES."""
    sent = []

    class Machine:
        link = None  # (no ESP link: no stream to listen to; the window is asked for)

        def esp(self, text, wait=0.5):
            sent.append(text)
            if text != f"imu {imuwindow.STREAM_HZ}":
                return {"lines": []}
            return {"lines": [{"text": "imu 0 0 8192 0 0 0 0 1234567"}] * per_read, "lost": 3}

    if ok:
        assert np.allclose(imuturn.gravity(Machine()), [0, 0, 1])
    else:
        with pytest.raises(Refused, match=r"30 IMU samples in 3 reads .*\(10, 3\)"):
            imuturn.gravity(Machine())
    assert sent.count(f"imu {imuwindow.STREAM_HZ}") == reads and sent[-1] == "imu 0"


# 12-07 22:28 (REAL, motor power off; link log 130424, the zero check's `imu_turns` at imu_rev 1868): the reads the IMU read against (the last
# pose's angles plus the stored zero), the stored calibration's axes and level, and the gravity the logged five best tilts fit (plate frame,
# then sensor frame; the fit reproduces all five to 0.001°). The camera's crank error, rounded to whole turns, is (0, 4, −2, 1, −3, 4).
REAL_Q = np.array([-0.9629803895950317, -0.6141196489334106, 0.07224091142416, 0.2437351644039154, 0.18383800983428955, -0.7612379789352417]) + np.array(
    [0.06884082479630604, -0.034236664402334305, -0.043242617393312976, 0.17093460096433977, 0.16584542667165453, 0.0709220270451848]
)
REAL_CAMERA = (0, 4, -2, 1, -3, 4)
REAL_A = np.array(
    [
        [-0.03252913354457997, -0.4927194429180633, 0.8695800170434876],
        [0.011467835826239765, -0.8701671787555204, -0.4926231518697844],
        [0.9994049950907297, -0.006052403421090627, 0.03395621004362938],
    ]
)
REAL_F = np.array([0.9983678017634253, -0.05018459421073901, 0.02726240829364545])  # the sensor's specific force direction, unit


@pytest.fixture(scope="module")
def real():
    cal = imucal.Cal(REAL_A, np.ones(3), np.zeros(3), np.array([0.003053883844972491, -0.014897825381727832]), 1868)
    return CrankIK(fresh_rig()), cal


def test_1207_2228_the_camera_turns_are_refused_not_taken(real):
    """The old ±1 search took (1, 0, 1, −1, −1, 1) at 2.33° (the one choice of the box inside 5°) and applied it. The camera's turns fit the same
    gravity at 0.41°, outside ±1, and 1104 choices lie within 5° of the gravity over ±4: the IMU must refuse, not pick."""
    ik, cal = real
    assert imuturn.tilt(ik, imuturn.turned(REAL_Q, list(range(6)), REAL_CAMERA), cal, REAL_F) < 1.0
    with pytest.raises(Refused, match="no whole turns fit alone"):
        imuturn.choose(ik, REAL_Q, list(range(6)), cal, REAL_F)


@pytest.mark.parametrize("legs,ks", [([2], (4,)), ([2], (-3,)), ([0, 3], (3, -4))])
def test_turns_beyond_one_are_put_back(setup, legs, ks):
    """A doubt of up to MAX_DOUBT turns a leg (the 12-07 record: 3-4 turns on three legs) is searched: the one choice that fits alone is taken."""
    ik, axes, q, f = setup
    out, _ = imuturn.choose(ik, imuturn.turned(q, legs, ks), legs, axes, f)
    assert np.allclose(out, q)


def test_a_doubt_beyond_the_search_is_refused(setup):
    """A leg 5 to 8 turns off is outside MAX_DOUBT: no choice in the box can be its truth, and none fits it alone, so every such case is refused
    (measured at this pose: 48 of 48, six legs, both signs)."""
    ik, axes, q, f = setup
    for leg in range(6):
        for k in (-8, -7, -6, -5, 5, 6, 7, 8):
            with pytest.raises(Refused):
                imuturn.choose(ik, imuturn.turned(q, [leg], [k]), [leg], axes, f)


def test_the_compiled_search_is_the_python_tilt(setup):
    """host/calrun/imusearch.py's loop gives, choice by choice, the tilt `tilt` gives (the same FK, the same bits to 1e-9°), inf where it does not close."""
    from host.calrun import imusearch

    ik, axes, q, f = setup
    A, up = imuturn.axes_frame(axes)
    legs = [0, 2, 5]
    t = imusearch.tilts(ik, q, legs, 2, A @ f, up)
    rng = np.random.default_rng(1)
    for c in rng.choice(t.size, size=60, replace=False):
        py = imuturn.tilt(ik, imuturn.turned(q, legs, imusearch.choice(int(c), len(legs), 2)), axes, f)
        assert (np.isfinite(py) == np.isfinite(t[c])) and (not np.isfinite(py) or abs(py - t[c]) < 1e-9), (c, py, t[c])


def test_fits_lists_the_choices_the_gate_reads(setup):
    """`fits` lists the four best and every choice under APART_DEG, and no other: the brute force over the box gives the same ones."""
    from itertools import product

    ik, axes, q, f = setup
    off = q.copy()
    off[[1, 4, 5]] += np.array([4, -3, 4]) * TURN  # the 12-07 22:28 turns: the box holds them
    table = imuturn.fits(ik, off, [1, 4, 5], axes, f)
    brute = sorted(
        (imuturn.tilt(ik, imuturn.turned(off, [1, 4, 5], ks), axes, f), ks) for ks in product(range(-imuturn.MAX_DOUBT, imuturn.MAX_DOUBT + 1), repeat=3)
    )
    brute = [(a, k) for a, k in brute if np.isfinite(a)]
    assert [k for _, k in table[:4]] == [k for _, k in brute[:4]]
    assert imuturn.candidates(table) == [k for a, k in brute if a < imuturn.APART_DEG]
    assert np.allclose([a for a, _ in table[:4]], [a for a, _ in brute[:4]], atol=1e-5)  # (deg; acos near 0 magnifies the last bit: #901)
