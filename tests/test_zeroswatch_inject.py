"""The tilt watch's fault-injection hook (a live test's detector-only zero offset): what it moves, what it labels, and what it may not write."""

from __future__ import annotations

import numpy as np
import pytest
from numpy.typing import NDArray

from core.rig import rig_of
from host.cal import imucal
from host.rules import zeroswatch
from kin.crank import CrankIK, pose_of, pose_rotation

ik = CrankIK(rig_of())
T = np.linspace(0.0, 1.0, 101)  # one look: 1 s at 100 Hz
TILT = (4.0, -3.0, 6.0)  # deg: a tilted pose the crank closes at
Z = 100.0  # mm
SENSOR_AXES = pose_rotation(0.0, 0.0, 30.0)
LEVEL = np.radians([0.4, -0.3])
LEVER = np.array([12.0, -8.0, 3.0])


def _cal() -> imucal.Cal:
    return imucal.Cal(A=SENSOR_AXES, ka=np.ones(3), ba=np.zeros(3), level=LEVEL, r_mm=LEVER)


def _reads() -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """A healthy plate at rest at TILT: the crank angles that close it, and the accelerometer's reading there (its axes, g)."""
    cal = _cal()
    rot = pose_rotation(*TILT)
    reading = cal.A.T @ (rot.T @ cal.up)
    q = np.tile(np.asarray(ik.solve(pose_of(rot, [0.0, 0.0, Z])), dtype=np.float64), (len(T), 1))
    return q, np.tile(reading, (len(T), 1))


# --- what the hook moves ----------------------------------------------------------------------------------------


def test_an_injected_leg_is_the_same_look_as_that_zero_error_on_the_reads():
    q, f = _reads()
    inj = zeroswatch.Injection.parse("2=10")
    via_hook = zeroswatch.look_residual_deg(_cal(), ik, T, q, f, fresh=True, inject=inj)
    q_err = q.copy()
    q_err[:, 2] += np.radians(10.0)
    direct = zeroswatch.look_residual_deg(_cal(), ik, T, q_err, f, fresh=True)
    assert via_hook == pytest.approx(direct, abs=1e-9)


def test_the_hook_does_not_change_the_reads_it_is_given():
    q, f = _reads()
    before = q.copy()
    zeroswatch.look_residual_deg(_cal(), ik, T, q, f, fresh=True, inject=zeroswatch.Injection.parse("0=10,3=-5"))
    assert np.array_equal(q, before)


def test_without_an_injection_the_look_is_unchanged():
    q, f = _reads()
    assert zeroswatch.look_residual_deg(_cal(), ik, T, q, f, fresh=True) == zeroswatch.look_residual_deg(
        _cal(), ik, T, q, f, fresh=True, inject=None
    )


# --- how it is written ---------------------------------------------------------------------------------------------


def test_the_spec_names_legs_and_the_rest_are_zero():
    assert zeroswatch.Injection.parse("2=10").offsets_deg == (0.0, 0.0, 10.0, 0.0, 0.0, 0.0)
    assert zeroswatch.Injection.parse("0=10, 3=-5").offsets_deg == (10.0, 0.0, 0.0, -5.0, 0.0, 0.0)


@pytest.mark.parametrize("spec", ["", "6=1", "-1=1", "1=2,1=3", "2", "x=1", "2=nan", "2=inf"])
def test_a_bad_spec_is_refused(spec):
    with pytest.raises(ValueError):
        zeroswatch.Injection.parse(spec)


def test_an_injection_needs_six_finite_offsets():
    with pytest.raises(ValueError, match="six finite"):
        zeroswatch.Injection((1.0, 2.0))


# --- how the watch labels what it raises, and what it may not write -------------------------------------------------


def test_every_status_the_watch_raises_while_injected_is_labeled_injected():
    w = zeroswatch.Watch(threshold_deg=2.0, inject=zeroswatch.Injection.parse("2=10"))
    statuses = []
    for r in (3.0, 3.0, 3.0):
        w, s = zeroswatch.step(w, r)
        statuses.append(s)
    assert statuses == ["injected suspect", "injected suspect", "injected doubt"]
    _, s = zeroswatch.step(w, float("inf"))
    assert s == "injected unclosed"


def test_an_injected_watch_never_may_write_doubted_zeros_and_a_plain_one_may():
    injected = zeroswatch.Watch(threshold_deg=2.0, inject=zeroswatch.Injection.parse("2=10"))
    plain = zeroswatch.Watch(threshold_deg=2.0)
    assert not zeroswatch.may_doubt(injected)
    assert zeroswatch.may_doubt(plain)
    w, s = zeroswatch.step(plain, 3.0)
    assert s == zeroswatch.SUSPECT and zeroswatch.may_doubt(w)  # unlabeled when not injected
