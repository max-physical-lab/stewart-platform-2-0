"""The crank's acceleration against the cap, at the host tick: a certification refuses a path past it (host/served/realscripts.py, realtwin).
The rig is the assets' (plant/plant.py ASSETS)."""

import numpy as np
import pytest

from kin.crank import CrankIK
from host.routines.generators import excite
from host.rules.scriptmath import Script
from host.safety import accel
from host.safety.accel import A_LIM
from host.base.rate import HOST_HZ
from host.cal.calibrate import HOME
from tests.built import fresh_rig


def _ticks(script, home, rate: float) -> list:
    """Every host tick's pose of `script` about `home` (no dedup: an acceleration is a difference of neighbours)."""
    return [np.asarray(home, float) + script.trajectory(i / rate) for i in range(int(script.duration * rate) + 1)]


AMP = 0.25  # the dry-run multiplier the bring-up recorders run the excite multisine at (host/calrun/calrecord.py)


def _excite(amp: float) -> Script:
    s = excite.build({"secs": 6.0, "taper": 1.0, "scale": 1.0})
    return Script(s.label, lambda t: amp * s.trajectory(t), s.duration)


def _ik() -> CrankIK:
    return CrankIK(fresh_rig())


def test_excite_past_the_full_stream_is_refused_and_the_message_names_time_and_leg():
    # the full stream (scale 1) is inside the cap (#1293): 1.5 times it is past
    poses = _ticks(_excite(1.5), HOME, HOST_HZ)
    th = accel.crank_path(_ik(), poses, HOST_HZ)
    acc, k, leg = accel.peak_accel(th, 1 / HOST_HZ)
    assert not accel.plannable(acc)
    assert A_LIM == 5000.0
    with pytest.raises(
        ValueError, match=rf"{acc:,.0f} deg/s² at t = {k / HOST_HZ:.4f} s \(leg {leg}\) > {accel.A_PLAN:,.0f}"
    ) as e:
        accel.check_poses(fresh_rig(), poses, HOST_HZ, "excite")
    assert "refused, not smoothed" in str(e.value)


def test_excite_at_the_default_scale_is_inside_the_cap():
    poses = _ticks(_excite(AMP), HOME, HOST_HZ)
    th = accel.crank_path(_ik(), poses, HOST_HZ)
    acc, _, _ = accel.peak_accel(th, 1 / HOST_HZ)
    assert accel.plannable(acc), acc
    accel.check_poses(fresh_rig(), poses, HOST_HZ, "excite")  # no raise


def test_a_gentle_cosine_passes():
    t = np.arange(0.0, 2.0 + 0.5 / HOST_HZ, 1 / HOST_HZ)  # one period of a 0.5 Hz heave, 20 mm, from rest at both ends
    poses = [np.asarray(HOME, float) + np.array([0, 0, 10 * (1 - np.cos(2 * np.pi * 0.5 * x)), 0, 0, 0]) for x in t]
    accel.check_poses(fresh_rig(), poses, HOST_HZ, "cosine")  # no raise
