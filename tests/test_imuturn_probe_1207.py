"""The 12-07 REAL probe run (felix link log 20261207-052438, #340): six doubted legs whose gravity alone cannot tell the forty whole-turn
choices apart. The probes' changes do (host/calrun/imuturn.py choose_probed), with the calibration rev 1732 and CAD legs the run used. Pinned
here: the record's own decision (truth 0.113°, the next 0.273°; D_OK 0.17, D_APART 0.20: accepted, with the margins the run had), and every
two-leg mislabel at the two poses (gravity refuses those sharing a vertex; the probes resolve them, none wrong)."""

import itertools

import numpy as np
import pytest

from host.base.refused import Refused
from host.calrun import imuturn as T
from host.cal import imucal
from kin.crank import CrankIK
from tests.built import fresh_rig

# The run's record (imu_probes, 20261207-052438): reads q, legs, probes (leg, direction), candidates, measured changes df, rev 1732's IMU.
A = np.array(
    [
        [-0.03252913354457997, -0.4927194429180633, 0.8695800170434876],
        [0.011467835826239765, -0.8701671787555204, -0.4926231518697844],
        [0.9994049950907297, -0.006052403421090627, 0.03395621004362938],
    ]
)
KA = np.array([1.0020566047804695, 0.9885749266836922, 1.0194448578640753])
BA = np.array([0.030827804386230617, 9.007502619644263e-06, 0.14579649323962657])
LEVEL = np.array([0.003053883844972491, -0.014897825381727832])
Q = np.array([-0.12856611498001613, 0.24754557546481834, -0.225591975096618, 0.286066228511377, -0.16208212439770936, 0.2443822834274359])
LEGS = [0, 1, 2, 3, 4, 5]
PROBES = [[0, -1], [1, 1], [2, -1], [3, 1], [4, -1], [5, 1]]
CANDS = [
    [0, 0, 0, 0, 0, 0],
    [1, 0, 1, 0, 1, 0],
    [1, 1, 1, 1, 1, 1],
    [0, 1, 0, 1, 0, 1],
    [0, -1, 0, -1, 0, -1],
    [0, -1, 1, 0, 0, -1],
    [-1, 0, -1, 0, -1, 0],
    [-1, 1, -1, 1, -1, 1],
    [1, -1, 1, -1, 1, -1],
    [1, 1, -1, -1, 0, 0],
    [-1, -1, -1, -1, -1, -1],
    [0, -1, 0, -1, 1, 0],
    [-1, -1, 0, 0, 1, 1],
    [-1, -1, 0, 0, 0, 0],
    [0, 0, 1, 1, -1, -1],
    [1, 0, 0, -1, 0, -1],
    [0, 0, -1, -1, 0, 0],
    [1, 0, 0, -1, 1, 0],
    [0, 0, 0, 0, -1, -1],
    [0, -1, 1, 0, 1, 0],
    [-1, 0, 0, 1, -1, 0],
    [1, 0, 1, 0, 0, -1],
    [0, 0, 1, 1, 0, 0],
    [-1, 0, -1, 0, 0, 1],
    [1, 1, 0, 0, 0, 0],
    [0, 0, 0, 0, 1, 1],
    [0, 1, -1, 0, -1, 0],
    [-1, 0, 0, 1, 0, 1],
    [-1, -1, 0, 0, -1, -1],
    [0, 1, -1, 0, 0, 1],
    [0, 1, 0, 1, -1, 0],
    [-1, -1, -1, -1, 0, 0],
    [0, 0, -1, -1, -1, -1],
    [-1, -1, 1, 1, 0, 0],
    [1, 1, 0, 0, -1, -1],
    [0, 0, 1, 1, 1, 1],
    [-1, -1, 1, 1, -1, -1],
    [0, 0, -1, -1, 1, 1],
    [1, 1, 1, 1, 0, 0],
    [1, 1, 0, 0, 1, 1],
]
DF = [
    np.array(x)
    for x in np.array(
        [
            [-0.00019283420818794195, -0.05361496033081953, -0.03275783223636952],
            [0.00010492743206225175, -0.054049103916262144, -0.02549596532101546],
            [-0.006485044725821121, 0.0554077581127652, -0.029707297348067697],
            [-0.005851080968746758, 0.05002471210173273, -0.03265516002183096],
            [-0.0036459949448336415, -0.002393543833450522, 0.06295120375453518],
            [-0.0037640877902457293, 0.005663255457055552, 0.05998926270106825],
        ]
    ).tolist()
]
ZERO = (0, 0, 0, 0, 0, 0)
POSES = {"home": np.zeros(6), "real-1205": np.array([-0.21, -0.29, 31.98, 3.46, 0.10, 0.0])}


@pytest.fixture(scope="module")
def rig():
    r = fresh_rig()
    return r, CrankIK(r)


def _cal():
    return imucal.Cal(A, KA, BA, LEVEL, 1732)


def test_the_1207_probes_choose_the_reads_with_the_runs_margins(rig):
    _, ik = rig
    cal = _cal()
    sift = T.Sift(ik, Q, LEGS, [tuple(c) for c in CANDS], cal)
    for (leg, d), f in zip(PROBES, DF, strict=True):
        sift.add((leg, d), f)
    table = sift.choose()
    out = T.turned(Q, LEGS, table[0][1])
    assert table[0][1] == ZERO
    assert table[0][0] == pytest.approx(0.1128, abs=2e-3)  # the run's truth (its log: 0.113°)
    assert table[1][0] == pytest.approx(0.2732, abs=3e-3)  # the next choice (its log: 0.273°, (1, −1, 1, −1, 1, −1))
    assert table[0][0] <= T.D_OK_DEG and table[1][0] >= T.D_APART_DEG
    assert np.allclose(out, Q)


@pytest.mark.parametrize("where", list(POSES))
def test_every_two_leg_mislabel_is_resolved_by_gravity_or_the_probes(rig, where):
    """gravity alone refuses the mislabels whose two legs share a vertex (12-05's table: 12 of 60 here); the probes resolve each of them,
    and every mislabel gravity accepts is the truth."""
    _, ik = rig
    axes = _cal()
    q = ik.solve(POSES[where])
    f = T.vertical(ik, q, axes)
    refused = resolved = 0
    for legs in itertools.combinations(range(6), 2):
        for ks in itertools.product((-1, 1), repeat=2):
            off = T.turned(q, list(legs), ks)
            if not np.isfinite(T.tilt(ik, off, axes, f)):
                continue
            try:
                out, _ = T.choose(ik, off, list(legs), axes, f)
                assert np.allclose(out, q)
                continue
            except Refused:
                refused += 1
            cands = T.candidates(T.fits(ik, off, list(legs), axes, f))
            sift = T.Sift(ik, off, list(legs), cands, axes)
            while (ask := sift.next()) is not None:
                sift.add(ask, T.change(ik, q, *ask, axes))
            out = T.turned(off, list(legs), sift.choose()[0][1])
            assert np.allclose(out, q)
            resolved += 1
    assert refused == resolved and refused > 0
