"""The crank's acceleration against the cap (X68), at the host tick: a certification refuses a path past it (realscripts, realtwin) and the
runtime guard (realrun's AccelGuard) stops a commanded crank past it. The rig is the current geometry (SP2_CURRENT_ASSETS: the felix assets;
a stale local web/assets gives a 68.8 mm crank and wrong cranks), so an unset variable fails, not skips."""

import json
import os
import pathlib

import numpy as np
import pytest

from balance.kin import CrankIK
from host import accel_check, realscripts
from host.accel_bound import A_LIM
from host.rate import RATE
from ident.calibrate import HOME


def _rig() -> dict:
    d = os.environ.get("SP2_CURRENT_ASSETS")
    if not d:
        pytest.fail("SP2_CURRENT_ASSETS unset: the current rig.json (the felix assets) is the one these numbers are for")
    return json.loads((pathlib.Path(d) / "rig.json").read_text())


def _ik() -> CrankIK:
    return CrankIK(_rig())


def test_excite_at_scale_one_is_refused_past_the_cap_and_the_message_names_time_and_leg():
    poses = realscripts.ticks(realscripts.excite(1.0, 6.0, 1.0), HOME, RATE)
    th = accel_check.crank_path(_ik(), poses, RATE)
    acc, k, leg = accel_check.peak_accel(th, 1 / RATE)
    assert not accel_check.within(acc)
    assert A_LIM == 5000.0
    with pytest.raises(ValueError, match=rf"{acc:,.0f} deg/s² at t = {k / RATE:.4f} s \(leg {leg}\) > 5,000") as e:
        accel_check.check_poses(_rig(), poses, RATE, "excite")
    assert "refused, not smoothed (X68)" in str(e.value)


def test_excite_at_the_default_scale_is_inside_the_cap():
    poses = realscripts.ticks(realscripts.excite(**realscripts.DEFAULTS), HOME, RATE)
    th = accel_check.crank_path(_ik(), poses, RATE)
    acc, _, _ = accel_check.peak_accel(th, 1 / RATE)
    assert accel_check.within(acc), acc
    accel_check.check_poses(_rig(), poses, RATE, "excite")  # no raise


def test_a_gentle_cosine_passes():
    t = np.arange(0.0, 2.0 + 0.5 / RATE, 1 / RATE)  # one period of a 0.5 Hz heave, 20 mm, from rest at both ends
    poses = [np.asarray(HOME, float) + np.array([0, 0, 10 * (1 - np.cos(2 * np.pi * 0.5 * x)), 0, 0, 0]) for x in t]
    accel_check.check_poses(_rig(), poses, RATE, "cosine")  # no raise


def test_the_runtime_guard_passes_a_smooth_path_and_stops_a_velocity_step():
    g = accel_check.AccelGuard()
    for i in range(3000):  # a 2° sine at 1 Hz on every leg (about 80 deg/s²): no tick past the cap
        t = i / RATE
        g.push(t, np.radians(np.full(6, 2 * np.sin(2 * np.pi * t))))
    g.reset()
    q = 0.0
    with pytest.raises(RuntimeError, match=r"commanded crank accelerates .* deg/s² \(leg 0, t = 0\.0\d+ s\) > 5,000 deg/s²"):
        for i in range(10):  # still for 5 ticks, then 10°/s: a velocity step of 8,000 deg/s² over one tick (1.25 ms)
            if i >= 5:
                q += np.radians(10.0) / RATE
            g.push(i / RATE, np.full(6, q))


def test_the_guard_needs_two_ticks_for_a_reference_then_checks():
    g = accel_check.AccelGuard()
    g.push(0.0, np.zeros(6))
    g.push(1 / RATE, np.radians(np.full(6, 50.0)) / 1000)  # the reference is the first velocity: never a stop on it
    assert g.n == 2
