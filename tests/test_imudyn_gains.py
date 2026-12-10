"""The gyro's gains are fitted only when the record turns every axis (host/cal/imudyn.py GAIN_TURN_SD, #364). A record that turns one axis
cannot separate its gains from the encoders' own gain error, so the gains stay at the datasheet's centre there, and the mount is the one
that error leaves; a record that turns every axis still fits its gains. Synthetic: host/emu/imusim.py's truth, with the encoders' plate
rate over-read on the roll axis by 25 % (the 12-05 h record's mechanism: its gains and mount moved the same way)."""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from host.cal import imudyn as D
from host.emu import imusim as S
from host.sense import imumount as IM

ROLL_ERR = (1.25, 1.0, 1.0)  # the encoders' plate rate over-read on the roll axis (the body x)


@pytest.fixture(scope="module")
def mount():
    return IM.plate_frame()


@pytest.fixture(scope="module")
def truth(mount):
    A0 = IM.candidates(mount)[0]
    return A0, S.Truth(A=A0 @ Rotation.from_rotvec(np.radians([1.5, -2.0, 1.0])).as_matrix(), r=mount.r)


def _fit(tr, A0, moves, err=None, secs=40.0):
    rec = S.record(tr, secs=secs, moves=moves)
    t = D.host_times(rec["stamp"], rec["arrive"])
    m = D.motion(rec["enc_t"], rec["enc_pose"])
    if err is not None:
        m = dataclasses.replace(m, w=m.w * np.asarray(err, float))
    return D.fit_gyro(m, t, rec["w"], A0)


def test_a_one_axis_record_holds_its_gains_at_the_datasheet(truth):
    A0, tr = truth
    g = _fit(tr, A0, (0, 0, 0, 1, 0, 0), err=ROLL_ERR)
    assert g.gains_held
    assert (g.k == 1.0).all()
    assert np.allclose(g.sd["k"], D.KG_TOL)  # (a held gain reports its prior's sd: not excited)


def test_holding_the_gains_takes_the_mount_back_from_the_encoder_error(truth, monkeypatch):
    """The same record with the rule off (GAIN_TURN_SD infinite: the free fit) puts the gains on the encoder error (k 0.77 on the sensor's
    axis) and the mount several degrees off; held, the mount is within the one-axis record's own accuracy (about 2° without the error)."""
    A0, tr = truth
    held = _fit(tr, A0, (0, 0, 0, 1, 0, 0), err=ROLL_ERR)
    monkeypatch.setattr(D, "GAIN_TURN_SD", np.inf)
    free = _fit(tr, A0, (0, 0, 0, 1, 0, 0), err=ROLL_ERR)
    assert not free.gains_held
    assert free.k.min() < 0.85  # (the gain absorbs the encoder error)
    assert D.angle(held.A, tr.A) < np.radians(2.5)
    assert D.angle(free.A, tr.A) > 2 * D.angle(held.A, tr.A)


def test_a_record_turning_every_axis_fits_its_gains(truth):
    A0, tr = truth
    g = _fit(tr, A0, (1, 1, 1, 1, 1, 1), secs=50.0)
    assert not g.gains_held
    assert g.k == pytest.approx(tr.kg, abs=3e-3)
    assert D.angle(g.A, tr.A) < np.radians(0.2)


def test_the_gain_hold_is_reported(truth):
    A0, tr = truth
    g = _fit(tr, A0, (0, 0, 0, 1, 0, 0), err=ROLL_ERR)
    assert D.GAIN_TURN_SD == pytest.approx(D.ROT_TOL / 4)
    assert g.gains_held is True
